"""NFL playoff seeding with tiebreakers, vectorized over all scenarios.

Every scenario has the same 32 teams, so results are held in dense numpy arrays
indexed [scenario, team] / [scenario, team, opponent] and every tiebreaker is
computed for all scenarios at once (looping only over the 8 divisions and 2
conferences).

The model needs only duckdb and numpy: DuckDB encodes the simulator rows as
small integers on the way in and decodes the result on the way out, so no
dataframe library is imported and no string column ever reaches Python.

Semantics (kept identical to the previous polars implementation):
- A tie counts as half a win (credit 0.5) for standings and for every
  percentage tiebreaker (h2h, division, conference, common games, SOS).
  Strength of victory counts only true wins. Output 'wins' is actual wins,
  plus a separate 'ties' column.
- Win credit is carried as integer half-wins (win 2, tie 1) in the pairwise
  arrays and halved only where a percentage is formed; halves are exact in
  floating point, so the percentages are unchanged.
- A tiebreaker value that the old implementation left null is encoded as -inf:
  in a descending struct rank null sorts below every value and equals only
  another null, which -inf reproduces.
- Strength of victory / schedule are means summed sequentially in the order
  the team's games appear (home games in simulator order, then away games),
  which is bit-for-bit what the polars group_by mean produced. np.bincount
  accumulates its weights in input order, so it gives the same sums.
"""
import numpy as np

NULL = -np.inf

LABELS = [
    "wins", "head-to-head", "division record", "common games",
    "conference record", "strength of victory", "strength of schedule", "team name",
]
(WINS, H2H, DIV_RECORD, COMMON, CONF_RECORD, SOV, SOS, TEAM_NAME) = range(len(LABELS))


def _sql_list(values):
    return "[" + ", ".join("'" + v.replace("'", "''") + "'" for v in values) + "]"


def _h2h(w2, eq):
    """Head-to-head among teams of the same group with identical win credit.

    w2: (S, n, n) half-wins of group team i over group team j; eq: (S, n, n)
    same win credit. Returns (h2h_wins, h2h_games, has_row); has_row is False
    for a team with no same-wins partner (the old join produced no row).
    """
    mask = eq & ~np.eye(eq.shape[1], dtype=bool)
    h2h_wins = (w2 * mask).sum(-1) * 0.5
    h2h_games = ((w2 + w2.transpose(0, 2, 1)) * mask).sum(-1) * 0.5
    return h2h_wins, h2h_games, mask.any(-1)


def _common(g, w2):
    """Record against common opponents of the candidate group.

    g, w2: (S, n, T) games / half-wins of each group team against every team.
    Common = played by >= 2 group teams when the group has 4 teams, otherwise
    by every group team. Returns common_pct, nan where there are no such games.
    """
    n = g.shape[1]
    threshold = 2 if n == 4 else n
    common = (np.count_nonzero(g, axis=1) >= threshold)[:, None, :]
    cg = (g * common).sum(-1)
    cw = (w2 * common).sum(-1) * 0.5
    with np.errstate(invalid="ignore"):
        return np.where(cg > 0, cw / (cg + 1e-10), np.nan)


def _rank(keys):
    """Ordinal descending rank (1 = best) over lexicographic keys within each row group.

    keys: list of (S, n) arrays, highest priority first; the last key must be
    unique within a group (team name order).
    """
    order = np.lexsort([-k for k in reversed(keys)], axis=1)
    rank = np.empty(order.shape, dtype=np.int64)
    np.put_along_axis(rank, order, np.arange(1, order.shape[1] + 1)[None, :], 1)
    return rank


def _group_key(eq):
    """Flat index of the first team of each team's wins-group, for _differs."""
    S, n = eq.shape[:2]
    return np.arange(S)[:, None] * n + eq.argmax(-1)


def _differs(key, c):
    """True where criterion c takes more than one value in the team's wins-group.

    A group is mixed exactly when some member differs from its first team.
    """
    mixed = np.zeros(c.size, dtype=bool)
    mixed[key[c != c.ravel()[key]]] = True
    return mixed[key]


def _label(conds_labels, default):
    """First label whose condition holds (np.select over label codes)."""
    conds, labels = zip(*conds_labels)
    return np.select(conds, labels, default).astype(np.int8)


def model(dbt, sess):
    teams = dbt.ref("nfl_ratings").select("team, conf, division").fetchall()
    team_names = sorted(t for t, _, _ in teams)
    T = len(team_names)
    code = {t: i for i, t in enumerate(team_names)}
    names_sql = _sql_list(team_names)

    # team codes follow name order; credit is in half-wins (win 2, tie 1, loss 0)
    sim = dbt.ref("nfl_reg_season_simulator").select(f"""
        scenario_id,
        (list_position({names_sql}, home_team) - 1)::UTINYINT as h,
        (list_position({names_sql}, visiting_team) - 1)::UTINYINT as v,
        (case when winning_team is null then 1 when winning_team = home_team then 2 else 0 end)::UTINYINT as h2,
        (case when winning_team is null then 1 when winning_team = visiting_team then 2 else 0 end)::UTINYINT as v2
    """).fetchnumpy()
    # fetchnumpy masks nulls: a null here is a team that is not in nfl_ratings
    if any(np.ma.is_masked(a) for a in sim.values()):
        raise ValueError("simulator has a null scenario_id or a team missing from nfl_ratings")
    sid, h, v = (np.asarray(sim[k]) for k in ("scenario_id", "h", "v"))

    # dense scenario index without sorting (ids are a compact integer range)
    lo = sid.min()
    offset = sid - lo
    if offset.max() < 16 * len(sid):
        present = np.bincount(offset) > 0
        scenario_ids = np.flatnonzero(present) + lo
        sidx = (np.cumsum(present) - 1)[offset]
    else:
        scenario_ids, sidx = np.unique(sid, return_inverse=True)
    S = len(scenario_ids)

    # long perspective, same row order as before: all home rows, then all away rows
    base = sidx * T
    sh, sv = base + h, base + v
    st = np.concatenate([sh, sv])  # scenario * T + team
    so = np.concatenate([sv, sh])  # scenario * T + opponent
    L_w2 = np.concatenate([np.asarray(sim["h2"]), np.asarray(sim["v2"])])

    counts = np.bincount(st * 3 + L_w2, minlength=S * T * 3).reshape(S, T, 3)
    games = counts.sum(-1)
    true_wins = counts[:, :, 2]
    ties = counts[:, :, 1]
    wins = true_wins + 0.5 * ties  # win credit
    if (games == 0).any():
        raise ValueError("every team must play at least one game in every scenario")

    # pairwise half-wins / games in the smallest integer type that cannot
    # overflow (uint8 for any real schedule): 10 MB each at 10k scenarios
    pair_dtype = np.min_scalar_type(4 * int(games.max()))
    sto = st * T + np.concatenate([v, h])
    W2 = np.zeros(S * T * T, dtype=pair_dtype)
    np.add.at(W2, sto, L_w2.astype(pair_dtype, copy=False))
    G = np.zeros(S * T * T, dtype=pair_dtype)
    np.add.at(G, sto, np.ones(len(sto), dtype=pair_dtype))
    W2 = W2.reshape(S, T, T)
    G = G.reshape(S, T, T)
    del sto

    t_conf = np.array([None] * T, dtype=object)
    t_div = np.array([None] * T, dtype=object)
    for t, c, d in teams:
        t_conf[code[t]] = c
        t_div[code[t]] = d
    # division games match on division name only (as before), conference on conf
    same_div = t_div[:, None] == t_div[None, :]
    same_conf = t_conf[:, None] == t_conf[None, :]
    div_code = np.unique(same_div, axis=0, return_inverse=True)[1].ravel()

    def _pct(mask):
        mask = mask.astype(np.uint32)
        w = np.einsum("sto,to->st", W2, mask) * 0.5
        n = np.einsum("sto,to->st", G, mask)
        losses = n - w
        return w / (w + losses + 1e-10)

    div_pct = _pct(same_div)
    conf_pct = _pct(same_conf)

    # sequential sums in row order; adding 0.0 for a non-win leaves a sum unchanged
    opp_pct = (wins / games).ravel()[so]
    sos = np.bincount(st, weights=opp_pct, minlength=S * T).reshape(S, T) / games
    sov = np.bincount(st, weights=np.where(L_w2 == 2, opp_pct, 0.0), minlength=S * T).reshape(S, T)
    with np.errstate(invalid="ignore"):
        sov = np.where(true_wins > 0, sov / true_wins, 0.5)
    del st, so, L_w2, opp_pct

    name_rank = np.arange(T, dtype=float)  # codes are already in name order
    srow = np.arange(S)[:, None]

    # conferences in first-appearance order (the old categorical sort order)
    conferences = list(dict.fromkeys(c for _, c, _ in teams))

    blocks = []  # per conference: (team, rank, label), each (S, conference size)
    for conf in conferences:
        out_team, out_rank, out_label = [], [], []
        conf_teams = np.array([i for i in range(T) if t_conf[i] == conf])
        divisions = list(dict.fromkeys(t_div[conf_teams]))

        # ---- division winners: wins, h2h, div, common, conf, sov ----
        winners, winner_labels, winner_h2h, winner_common = [], [], [], []
        for div in divisions:
            members = np.array([i for i in conf_teams if t_div[i] == div])
            n = len(members)
            wins_m = wins[:, members]
            eq = wins_m[:, :, None] == wins_m[:, None, :]
            hw, hg, has = _h2h(W2[:, members[:, None], members[None, :]], eq)
            h2h_c = np.where(has, hw / (hg + 1e-10), 0.5)
            cpct = _common(G[:, members], W2[:, members])
            common_c = np.where(np.isnan(cpct), NULL, cpct)
            crit = [wins_m, h2h_c, div_pct[:, members], common_c, conf_pct[:, members], sov[:, members]]
            rank = _rank(crit + [np.broadcast_to(name_rank[members], (S, n))])

            key = _group_key(eq)
            label = _label([
                (eq.sum(-1) == 1, WINS),
                (_differs(key, crit[1]), H2H),
                (_differs(key, crit[2]), DIV_RECORD),
                (_differs(key, crit[3]), COMMON),
            ], CONF_RECORD)
            first = np.argmax(rank == 1, axis=1)
            pick = (np.arange(S), first)
            winners.append(members[first])
            winner_labels.append(label[pick])
            # division-stage h2h / common values, as the seeding criteria see them
            winner_h2h.append(np.where(has & (hg > 0), hw / (hg + 1e-10), 0.5)[pick])
            winner_common.append(common_c[pick])
        winners = np.stack(winners, axis=1)  # (S, n_div)

        # ---- seed division winners: wins, h2h, common, conf, sov, sos ----
        # Kept from the previous implementation: its joins of the seeding-stage
        # h2h / common metrics (and tiebreaker label) onto the division-winner
        # rows collided with the division-stage columns of the same name, so
        # the seeding ranks on the division-stage h2h and common games values
        # and reports the division-stage tiebreaker for seeds 1-4.
        m = winners
        n = m.shape[1]
        crit = [wins[srow, m], np.stack(winner_h2h, axis=1), np.stack(winner_common, axis=1),
                conf_pct[srow, m], sov[srow, m], sos[srow, m]]
        seed_rank = _rank(crit + [name_rank[m]])
        out_team.append(m)
        out_rank.append(seed_rank)
        out_label.append(np.stack(winner_labels, axis=1))

        # ---- wildcards: wins, h2h, div, common, conf, sov, sos ----
        is_winner = (conf_teams[None, :, None] == winners[:, None, :]).any(-1)
        n_wc = len(conf_teams) - len(divisions)
        m = conf_teams[np.argsort(is_winner, axis=1, kind="stable")[:, :n_wc]]
        wins_m = wins[srow, m]
        eq = wins_m[:, :, None] == wins_m[:, None, :]
        hw, hg, has = _h2h(W2[srow[:, :, None], m[:, :, None], m[:, None, :]], eq)
        h2h_c = np.where(has & (hg > 0), hw / (hg + 1e-10), 0.5)
        cpct = _common(G[srow, m], W2[srow, m])
        crit = [wins_m, h2h_c, div_pct[srow, m], np.where(np.isnan(cpct), 0.5, cpct),
                conf_pct[srow, m], sov[srow, m], sos[srow, m]]
        wc_rank = _rank(crit + [name_rank[m]])

        key = _group_key(eq)
        same_division = ~_differs(key, div_code[m])
        differs = [_differs(key, c) for c in crit]
        # all tied teams in one division: h2h, division, common, else conference
        # record; otherwise walk every criterion, falling back to team name
        same_div_label = _label([
            (differs[1], H2H), (differs[2], DIV_RECORD), (differs[3], COMMON),
        ], CONF_RECORD)
        diff_div_label = _label([
            (differs[1], H2H), (differs[2], DIV_RECORD), (differs[3], COMMON),
            (differs[4], CONF_RECORD), (differs[5], SOV), (differs[6], SOS),
        ], TEAM_NAME)
        wc_label = np.where(eq.sum(-1) == 1, WINS,
                            np.where(same_division, same_div_label, diff_div_label))

        top = wc_rank <= 3
        # exactly 3 per scenario; boolean indexing keeps row-major order
        out_team.append(m[top].reshape(S, 3))
        out_rank.append((wc_rank[top] + n).reshape(S, 3))
        out_label.append(wc_label[top].reshape(S, 3))

        # ---- everyone else: by win credit only ----
        # (ordering among equal win credit was arbitrary before; here it is by name)
        rest = m[~top].reshape(S, n_wc - 3)
        rest_wins = wins[srow, rest]
        k = rest.shape[1]
        rest_rank = _rank([rest_wins, -name_rank[rest]])
        conf_wins = wins[:, conf_teams]
        multi = (conf_wins != conf_wins[:, :1]).any(1)
        out_team.append(rest)
        out_rank.append(rest_rank + n + 3)
        out_label.append(np.broadcast_to(np.where(multi, WINS, TEAM_NAME)[:, None], (S, k)))

        team = np.concatenate(out_team, axis=1)
        rank = np.concatenate(out_rank, axis=1)
        label = np.concatenate(out_label, axis=1)
        order = np.argsort(rank, axis=1)
        blocks.append((conf, *(np.take_along_axis(a, order, 1) for a in (team, rank, label))))

    # assemble: per scenario, conferences in order, ranks ascending
    team = np.concatenate([b[1] for b in blocks], axis=1)
    rank = np.concatenate([b[2] for b in blocks], axis=1)
    label = np.concatenate([b[3] for b in blocks], axis=1)
    conf_idx = np.concatenate([np.full(b[1].shape[1], i) for i, b in enumerate(blocks)])
    conf_idx = np.broadcast_to(conf_idx, team.shape)

    # decode in DuckDB: gather strings from constant lists, keeping row order
    sess.register("__nfl_tiebreakers_codes", {
        "scenario_id": np.repeat(scenario_ids, team.shape[1]).astype(np.int64),
        "team": team.ravel().astype(np.uint8),
        "conference": conf_idx.ravel().astype(np.uint8),
        "wins": true_wins[srow, team].ravel().astype(np.uint32),
        "ties": ties[srow, team].ravel().astype(np.uint32),
        "rank": rank.ravel().astype(np.uint32),
        "tiebreaker_used": label.ravel().astype(np.uint8),
    })
    return sess.sql(f"""
        select
            scenario_id,
            {names_sql}[team + 1] as team,
            {_sql_list([b[0] for b in blocks])}[conference + 1] as conference,
            wins,
            ties,
            rank,
            {_sql_list(LABELS)}[tiebreaker_used + 1] as tiebreaker_used
        from __nfl_tiebreakers_codes
    """)
