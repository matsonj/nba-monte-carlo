import numpy as np
from typing import List, Dict, Tuple

# THIS MODEL IMPLEMENTS THE NBA TIEBREAKERS FOR TIES FOR PLAYOFF SEEDING
# THE RULES ARE AS FOLLOWS:
# Tiebreaker Basis – 2 Teams Tied
# (-) Tie breaker not needed (better overall winning percentage)
# (1) Better winning percentage in games against each other
# (2) Division leader wins a tie over a team not leading a division
# (3) Division won-lost percentage (only if teams are in same division)
# (4) Conference won-lost percentage
# (5) Better winning percentage against teams eligible for the playoffs in own
# conference (including teams that finished the regular season tied for a playoff
# position)
# (6) Better winning percentage against teams eligible for the playoffs in other
# conference (including teams that finished the regular season tied for a playoff
# position)
# (7) Better net result of total points scored less total points allowed against all
# opponents (“point differential”)
# Tiebreaker Basis – Three or More Teams Tied
# (-) Tie breaker not needed (better overall winning percentage)
# (1) Division leader wins tie from team not leading a division (this criterion is
# applied regardless of whether the tied teams are in the same division)
# (2) Better winning percentage in all games among the tied teams
# (3) Division won-lost percentage (only if all teams are in same division)
# (4) Conference won-lost percentage
# (5) Better winning percentage against teams eligible for the playoffs in own
# conference (including teams that finished the regular season tied for a playoff
# position)
# (6) Better net result of total points scored less total points allowed against all
# opponents (“point differential”)

# --- Tiebreaker Logic ---

def _calculate_win_percentage(wins: int, losses: int) -> float:
    """Calculates win percentage, handling division by zero."""
    if wins + losses == 0:
        return 0.0
    return wins / (wins + losses)

def _get_record_against_teams(team: str, opponent_list: List[str], all_h2h_records: Dict[Tuple[str, str], Tuple[int, int]]) -> Tuple[int, int]:
    """Calculates a team's W/L record against a specific list of opponents."""
    wins = 0
    losses = 0
    for opponent in opponent_list:
        if team == opponent: # Don't compare team against itself
            continue
        w, l = all_h2h_records.get((team, opponent), (0, 0))
        wins += w
        losses += l
    return wins, losses


# NOTE ON PERFORMANCE: team attributes (conf/division) are passed around as a plain
# dict (`team_info`) and division leadership is passed in as a set (`division_leaders`).
# `model()` does not call these rule functions once per scenario: it finds every tied group
# with numpy and calls them once per *distinct* tied group (see `model`).

class _NeedsPlayoffEligible(Exception):
    """Raised when a tie can only be broken by the 'record vs playoff-eligible teams' rules."""

class _EligibleProbe:
    """Stands in for a playoff-eligible list while a tied group is resolved once for all scenarios.

    The rule functions only ever iterate over the eligible lists, and only when a tie survives
    down to the playoff-eligible rules. Iterating this probe raises, which tells `model` that the
    group's result depends on the scenario's eligible teams and must be resolved per eligible set.
    """
    def __iter__(self):
        raise _NeedsPlayoffEligible()

def _sql_str_list(values) -> str:
    """Render a Python list of strings (or None) as a DuckDB VARCHAR[] literal."""
    items = ", ".join("NULL" if v is None else "'" + str(v).replace("'", "''") + "'" for v in values)
    return f"([{items}]::VARCHAR[])"

def break_two_way_tie(team1: str, team2: str,
                      all_h2h_records: Dict[Tuple[str, str], Tuple[int, int]],
                      all_div_records: Dict[str, Tuple[int, int]],
                      all_conf_records: Dict[str, Tuple[int, int]],
                      all_point_diffs: Dict[str, int],
                      team_info: Dict[str, dict],
                      playoff_eligible_east: List[str],
                      playoff_eligible_west: List[str]) -> Tuple[str, str]:
    """Apply NBA tiebreaker rules for two teams. Returns (winner, tiebreaker_used)."""

    # Raises KeyError for an unknown team (the caller skips the scenario, as before)
    team1_info = team_info[team1]
    team2_info = team_info[team2]

    # (-) Overall winning percentage is assumed to be equal for tied teams

    # (1) Better winning percentage in games against each other
    t1_h2h_wins, t2_h2h_wins = all_h2h_records.get((team1, team2), (0, 0))
    if t1_h2h_wins > t2_h2h_wins:
        return team1, "h2h_wins"
    if t2_h2h_wins > t1_h2h_wins:
        return team2, "h2h_wins"

    # (2) Division leader wins a tie over a team not leading a division
    # Note: Requires knowing which teams *won* their division overall, not just their record.
    # This information isn't directly available in the inputs. Assuming this check is implicitly handled
    # by overall record or needs external data. Skipping for now as it cannot be calculated.

    # (3) Division won-lost percentage (only if teams are in same division)
    if team1_info['division'] == team2_info['division']:
        t1_div_wins, t1_div_losses = all_div_records.get(team1, (0, 0))
        t2_div_wins, t2_div_losses = all_div_records.get(team2, (0, 0))
        t1_div_pct = _calculate_win_percentage(t1_div_wins, t1_div_losses)
        t2_div_pct = _calculate_win_percentage(t2_div_wins, t2_div_losses)
        if t1_div_pct > t2_div_pct:
            return team1, "division_record_pct"
        if t2_div_pct > t1_div_pct:
            return team2, "division_record_pct"

    # (4) Conference won-lost percentage
    t1_conf_wins, t1_conf_losses = all_conf_records.get(team1, (0, 0))
    t2_conf_wins, t2_conf_losses = all_conf_records.get(team2, (0, 0))
    t1_conf_pct = _calculate_win_percentage(t1_conf_wins, t1_conf_losses)
    t2_conf_pct = _calculate_win_percentage(t2_conf_wins, t2_conf_losses)
    if t1_conf_pct > t2_conf_pct:
        return team1, "conference_record_pct"
    if t2_conf_pct > t1_conf_pct:
        return team2, "conference_record_pct"

    # (5) Better winning percentage against teams eligible for the playoffs in own conference
    playoff_eligible_own_conf = playoff_eligible_east if team1_info['conf'] == 'East' else playoff_eligible_west
    t1_vs_eligible_own_wins, t1_vs_eligible_own_losses = _get_record_against_teams(team1, playoff_eligible_own_conf, all_h2h_records)
    t2_vs_eligible_own_wins, t2_vs_eligible_own_losses = _get_record_against_teams(team2, playoff_eligible_own_conf, all_h2h_records)
    t1_vs_eligible_own_pct = _calculate_win_percentage(t1_vs_eligible_own_wins, t1_vs_eligible_own_losses)
    t2_vs_eligible_own_pct = _calculate_win_percentage(t2_vs_eligible_own_wins, t2_vs_eligible_own_losses)
    if t1_vs_eligible_own_pct > t2_vs_eligible_own_pct:
        return team1, "vs_playoff_eligible_own_conf_pct"
    if t2_vs_eligible_own_pct > t1_vs_eligible_own_pct:
        return team2, "vs_playoff_eligible_own_conf_pct"

    # (6) Better winning percentage against teams eligible for the playoffs in other conference
    playoff_eligible_other_conf = playoff_eligible_west if team1_info['conf'] == 'East' else playoff_eligible_east
    t1_vs_eligible_other_wins, t1_vs_eligible_other_losses = _get_record_against_teams(team1, playoff_eligible_other_conf, all_h2h_records)
    t2_vs_eligible_other_wins, t2_vs_eligible_other_losses = _get_record_against_teams(team2, playoff_eligible_other_conf, all_h2h_records)
    t1_vs_eligible_other_pct = _calculate_win_percentage(t1_vs_eligible_other_wins, t1_vs_eligible_other_losses)
    t2_vs_eligible_other_pct = _calculate_win_percentage(t2_vs_eligible_other_wins, t2_vs_eligible_other_losses)
    if t1_vs_eligible_other_pct > t2_vs_eligible_other_pct:
        return team1, "vs_playoff_eligible_other_conf_pct"
    if t2_vs_eligible_other_pct > t1_vs_eligible_other_pct:
        return team2, "vs_playoff_eligible_other_conf_pct"

    # (7) Better net result of total points scored less total points allowed against all opponents (“point differential”)
    team1_diff = all_point_diffs.get(team1, -float('inf'))
    team2_diff = all_point_diffs.get(team2, -float('inf'))
    if team1_diff > team2_diff:
        return team1, "point_differential"
    # If point differentials are also equal (highly unlikely), default to team2
    return team2, "point_differential"

# --- New/Modified Helpers for Multi-Way ---

def _get_h2h_pct_among_tied(team: str, tied_group: List[str], all_h2h_records: Dict[Tuple[str, str], Tuple[int, int]]) -> float:
    """Calculates H2H win pct for a team ONLY against others in the tied_group."""
    wins, losses = _get_record_against_teams(team, tied_group, all_h2h_records)
    return _calculate_win_percentage(wins, losses)

def _get_div_pct(team: str, all_div_records: Dict[str, Tuple[int, int]]) -> float:
    """Gets division win pct from pre-calculated records."""
    wins, losses = all_div_records.get(team, (0, 0))
    return _calculate_win_percentage(wins, losses)

def _get_conf_pct(team: str, all_conf_records: Dict[str, Tuple[int, int]]) -> float:
    """Gets conference win pct from pre-calculated records."""
    wins, losses = all_conf_records.get(team, (0, 0))
    return _calculate_win_percentage(wins, losses)

def _get_vs_playoff_eligible_pct(team: str, own_conf_eligible: List[str], all_h2h_records: Dict[Tuple[str, str], Tuple[int, int]]) -> float:
    """Calculates win pct against playoff eligible teams in own conference."""
    wins, losses = _get_record_against_teams(team, own_conf_eligible, all_h2h_records)
    return _calculate_win_percentage(wins, losses)

# --- Main Multi-Way Tiebreaker Function (Refactored) ---
def break_multi_way_tie(tied_teams: List[str],
                        all_h2h_records: Dict[Tuple[str, str], Tuple[int, int]],
                        all_div_records: Dict[str, Tuple[int, int]],
                        all_conf_records: Dict[str, Tuple[int, int]],
                        all_point_diffs: Dict[str, int],
                        team_info: Dict[str, dict], # Used for team info (conf, div)
                        playoff_eligible_east: List[str],
                        playoff_eligible_west: List[str],
                        division_leaders: set) -> List[Tuple[str, str]]:
    """Apply NBA tiebreaker rules for three or more teams recursively."""

    # --- Base Cases ---
    num_tied = len(tied_teams)
    if num_tied == 0:
        return []
    if num_tied == 1:
        return [(tied_teams[0], "no_tie")]
    if num_tied == 2:
        # Use the dedicated two-way tiebreaker
        winner, tiebreaker = break_two_way_tie(tied_teams[0], tied_teams[1], all_h2h_records, all_div_records,
                                             all_conf_records, all_point_diffs, team_info,
                                             playoff_eligible_east, playoff_eligible_west)
        loser = tied_teams[1] if winner == tied_teams[0] else tied_teams[0]
        return [(winner, tiebreaker), (loser, tiebreaker)]

    # --- Recursive Multi-Way Tiebreaker Logic ---

    ranked_list: List[Tuple[str, str]] = []
    remaining_to_rank = list(tied_teams) # Start with all teams needing ranking

    # Helper to apply a sorting key and recursively rank subgroups
    def apply_tiebreaker(key_func, tiebreaker_name, higher_is_better=True) -> bool:
        nonlocal remaining_to_rank, ranked_list

        if not remaining_to_rank: return True # All teams ranked

        # Sort remaining teams based on the current criterion
        sorted_group = sorted(
            remaining_to_rank,
            key=key_func,
            reverse=higher_is_better
        )

        # Group teams by their score according to the current criterion
        grouped_by_score = []
        if sorted_group:
            current_group = [sorted_group[0]]
            current_score = key_func(sorted_group[0])
            for i in range(1, len(sorted_group)):
                team = sorted_group[i]
                score = key_func(team)
                if score == current_score:
                    current_group.append(team)
                else:
                    grouped_by_score.append(current_group)
                    current_group = [team]
                    current_score = score
            grouped_by_score.append(current_group)

        # Check if this tiebreaker resolved anything
        if len(grouped_by_score) > 1: # Did it create multiple rank levels?
             newly_ranked = []
             for group in grouped_by_score:
                 if len(group) == 1:
                     # This team is definitively ranked by this criterion
                     newly_ranked.append((group[0], tiebreaker_name))
                 else:
                     # This subgroup remains tied, needs further breaking (recursive call)
                     # Pass the subgroup back through the *entire* tiebreaker process
                     recursive_ranks = break_multi_way_tie(group, all_h2h_records, all_div_records,
                                                           all_conf_records, all_point_diffs, team_info,
                                                           playoff_eligible_east, playoff_eligible_west,
                                                           division_leaders)
                     newly_ranked.extend(recursive_ranks)

             ranked_list.extend(newly_ranked)
             remaining_to_rank = [] # All teams processed in this path
             return True # Tiebreaker applied and resolved fully (recursively)
        else:
            # Tiebreaker did not differentiate the group, move to the next rule
            return False

    # --- Apply Rules Sequentially ---

    # (1) Division leader wins tie from team not leading a division
    leaders = [t for t in remaining_to_rank if t in division_leaders]
    non_leaders = [t for t in remaining_to_rank if t not in leaders]

    if leaders and non_leaders: # Rule applies only if mix of leaders/non-leaders
        ranked_leaders = break_multi_way_tie(leaders, all_h2h_records, all_div_records,
                                             all_conf_records, all_point_diffs, team_info,
                                             playoff_eligible_east, playoff_eligible_west, division_leaders)
        ranked_non_leaders = break_multi_way_tie(non_leaders, all_h2h_records, all_div_records,
                                                 all_conf_records, all_point_diffs, team_info,
                                                 playoff_eligible_east, playoff_eligible_west, division_leaders)
        # Assign the 'division_leader' tag primarily to the leaders breaking the tie here
        ranked_list = [(t, "division_leader" if t in leaders else tb) for t, tb in ranked_leaders] + \
                      [(t, tb) for t, tb in ranked_non_leaders]
        return ranked_list # Tie resolved by this rule

    # If Rule 1 didn't apply or resolve, proceed with the group 'remaining_to_rank'

    # (2) Better winning percentage in all games among the tied teams
    if apply_tiebreaker(lambda t: _get_h2h_pct_among_tied(t, remaining_to_rank, all_h2h_records), "h2h_pct_among_tied"):
         return ranked_list

    # (3) Division won-lost percentage (only if ALL teams are in same division)
    first_team_div = team_info[remaining_to_rank[0]]['division']
    all_same_division = True
    for team in remaining_to_rank[1:]:
        if team_info[team]['division'] != first_team_div:
            all_same_division = False
            break

    if all_same_division:
        if apply_tiebreaker(lambda t: _get_div_pct(t, all_div_records), "division_record_pct"):
             return ranked_list

    # (4) Conference won-lost percentage
    if apply_tiebreaker(lambda t: _get_conf_pct(t, all_conf_records), "conference_record_pct"):
         return ranked_list

    # (5) Better winning percentage against teams eligible for the playoffs in own conference
    # Determine own conference playoff eligible list based on the first team (all tied teams are in the same conf)
    first_team_conf = team_info[remaining_to_rank[0]]['conf']
    own_conf_eligible = playoff_eligible_east if first_team_conf == 'East' else playoff_eligible_west
    if apply_tiebreaker(lambda t: _get_vs_playoff_eligible_pct(t, own_conf_eligible, all_h2h_records), "vs_playoff_eligible_own_conf_pct"):
         return ranked_list

    # (6) Better net result (Point Differential)
    # This is the final tiebreaker; it should fully rank the remaining teams.
    final_sort = sorted(remaining_to_rank, key=lambda t: all_point_diffs.get(t, -float('inf')), reverse=True)
    ranked_list.extend([(t, "point_differential") for t in final_sort])

    return ranked_list

def model(dbt, sess):
    # Small inputs: fetched as plain Python rows (30 teams, one row per game played). The (large)
    # simulator is aggregated inside DuckDB below rather than materialized in Python.
    teams_rel = dbt.ref("nba_teams")
    team_rows = [dict(zip(teams_rel.columns, row)) for row in teams_rel.fetchall()]
    results = dbt.ref("nba_raw_results").project('"HomeTm", "VisTm", winner, winner_pts, loser_pts').fetchall()

    # Create team info dictionary for faster lookups
    team_info = {row['team']: row for row in team_rows}

    # Mapping of full team names to abbreviations (names without a mapping are kept as-is)
    team_abbr_map = {row['team_long']: row['team'] for row in team_rows}
    all_teams = [row['team'] for row in team_rows]

    # --- Head-to-head wins per pair, and point differential per team, in one pass over the games ---
    # Every pair of teams gets an entry in both directions, (0, 0) if they have not played.
    all_h2h_records = {(t1, t2): (0, 0) for t1 in all_teams for t2 in all_teams if t1 != t2}
    # Every team gets an entry, 0 if it has no games.
    all_point_diffs = {team: 0 for team in all_teams}

    for home_full, vis_full, winner_full, winner_pts, loser_pts in results:
        home = team_abbr_map.get(home_full, home_full)
        vis = team_abbr_map.get(vis_full, vis_full)
        winner = team_abbr_map.get(winner_full, winner_full)

        if (home, vis) in all_h2h_records:
            home_wins, vis_wins = all_h2h_records[(home, vis)]
            if winner == home:
                home_wins += 1
            elif winner == vis:
                vis_wins += 1
            all_h2h_records[(home, vis)] = (home_wins, vis_wins)
            all_h2h_records[(vis, home)] = (vis_wins, home_wins)

        if winner_pts is not None and loser_pts is not None:
            # Point difference from the home team's perspective
            diff = winner_pts - loser_pts if (home is not None and home == winner) else loser_pts - winner_pts
            if home in all_point_diffs:
                all_point_diffs[home] += diff
            if vis in all_point_diffs:
                all_point_diffs[vis] -= diff

    # --- Division and conference records: head-to-head totals against same-division/conference teams ---
    all_div_records = {}
    all_conf_records = {}
    for team in all_teams:
        info = team_info[team]
        div_wins = div_losses = conf_wins = conf_losses = 0
        for opponent in all_teams:
            if opponent == team:
                continue
            w, l = all_h2h_records[(team, opponent)]
            opp_info = team_info[opponent]
            if info['division'] is not None and info['division'] == opp_info['division']:
                div_wins += w
                div_losses += l
            if info['conf'] is not None and info['conf'] == opp_info['conf']:
                conf_wins += w
                conf_losses += l
        all_div_records[team] = (div_wins, div_losses)
        all_conf_records[team] = (conf_wins, conf_losses)

    # --- Per-scenario standings, tie detection and ranking (vectorized) ---
    # The tiebreak *rules* above are untouched; what is vectorized is everything around them.
    # A tied group's finishing order depends only on (a) which teams are tied, (b) which of them
    # lead their division and, only if the tie survives to the playoff-eligible rules, (c) the
    # scenario's playoff-eligible teams. So instead of walking 10k scenarios in Python we:
    #   1. count wins per scenario/team in DuckDB and pivot them into a [scenario x team] matrix,
    #   2. sort each conference by wins (team name second) and find the runs of equal wins,
    #   3. resolve each DISTINCT (tied teams, division leaders among them) key once with the rule
    #      functions (a few thousand calls instead of one or more per scenario),
    #   4. scatter the resolved orders back to every scenario with numpy indexing,
    #   5. hand DuckDB integer columns and let it attach the strings, so no per-row Python
    #      objects (and no pandas) are involved on the way out.
    conf_names = ("East", "West")
    known_teams = [t for t in team_info if t is not None]
    conf_teams = [sorted(t for t in known_teams if team_info[t]['conf'] == c) for c in conf_names]
    # Teams outside East/West are never ranked but still count towards division leadership.
    idx_teams = conf_teams[0] + conf_teams[1] + [t for t in known_teams if team_info[t]['conf'] not in conf_names]
    n_teams = len(idx_teams)
    if max(len(ct) for ct in conf_teams) > 31:
        raise ValueError("nba_tiebreakers_optimized supports at most 31 teams per conference")

    # Wins per (scenario, team). Teams missing from nba_teams (and NULL winners) are dropped here;
    # they never reached the standings before either.
    sim = dbt.ref("reg_season_simulator").aggregate(
        "scenario_id, winning_team, count(*) AS wins", "scenario_id, winning_team"
    ).project(
        f"scenario_id::BIGINT AS scenario_id, list_position({_sql_str_list(idx_teams)}, winning_team) AS t, wins"
    ).filter("t > 0 AND scenario_id IS NOT NULL").fetchnumpy()

    if len(sim["scenario_id"]) == 0:
        import pandas as pd
        return pd.DataFrame([])

    scenario_ids, row_of = np.unique(sim["scenario_id"], return_inverse=True)
    n_scen = len(scenario_ids)
    wins = np.zeros((n_scen, n_teams), dtype=np.int64)  # 0 == team has no wins == absent from standings
    wins[row_of, sim["t"].astype(np.int64) - 1] = sim["wins"]

    # Undisputed division leaders: most wins in the division with nobody sharing that total.
    leader = np.zeros((n_scen, n_teams), dtype=bool)
    division_cols: Dict[str, List[int]] = {}
    for i, t in enumerate(idx_teams):
        if team_info[t]['division'] is not None:
            division_cols.setdefault(team_info[t]['division'], []).append(i)
    for cols in division_cols.values():
        sub = wins[:, cols]
        top = (sub == sub.max(axis=1, keepdims=True)) & (sub > 0)
        leader[:, cols] = top & (top.sum(axis=1, keepdims=True) == 1)

    # Pass 1 over conferences: standings order, playoff-eligible sets and tied runs.
    conf_state = []
    elig_mask = [np.zeros(n_scen, dtype=np.int64) for _ in conf_names]
    base = 0
    for ci, cteams in enumerate(conf_teams):
        n = len(cteams)
        conf_wins = wins[:, base:base + n]
        bit = np.left_shift(1, np.arange(n, dtype=np.int64))
        # Standings: wins desc, team name asc (columns are in name order, the sort is stable)
        order = np.argsort(-conf_wins, axis=1, kind='stable')
        sorted_wins = np.take_along_axis(conf_wins, order, axis=1)
        valid = sorted_wins > 0
        if not valid.any():
            base += n
            continue
        # Playoff eligible: top 10 plus anyone tied with 10th place
        n_present = valid.sum(axis=1)
        cutoff = np.clip(np.minimum(9, n_present - 1), 0, None)
        tenth_place_wins = sorted_wins[np.arange(n_scen), cutoff]
        elig_mask[ci] = ((conf_wins >= tenth_place_wins[:, None]) & (conf_wins > 0)) @ bit

        # Flatten the standings row-major; a "run" is a maximal group of teams with equal wins
        new_run = np.ones((n_scen, n), dtype=bool)
        new_run[:, 1:] = sorted_wins[:, 1:] != sorted_wins[:, :-1]
        pos_row, pos_rank = np.nonzero(valid)
        team_local = order[valid]
        run_start = np.flatnonzero(new_run[valid])
        run_len = np.diff(np.append(run_start, len(team_local)))
        team_bit = bit[team_local]
        group_mask = np.add.reduceat(team_bit, run_start)
        leader_mask = np.add.reduceat(team_bit * leader[pos_row, base + team_local], run_start)
        leader_mask[run_len <= 2] = 0  # division leadership only matters for 3+ team ties
        keys, run_result = np.unique(group_mask | (leader_mask << n), return_inverse=True)
        conf_state.append((ci, base, n, pos_row, pos_rank, run_start, run_len, keys.tolist(), run_result))
        base += n

    def _teams_in(mask: int, cteams: List[str]) -> List[str]:
        return [t for i, t in enumerate(cteams) if (mask >> i) & 1]

    labels: List[str] = []
    label_idx: Dict[str, int] = {}
    eligible_lists: List[Dict[int, List[str]]] = [{}, {}]

    out_row, out_team, out_conf, out_rank, out_label = [], [], [], [], []

    # Pass 2 over conferences: resolve each distinct tied group once, then broadcast.
    for ci, base, n, pos_row, pos_rank, run_start, run_len, keys, run_result in conf_state:
        cteams = conf_teams[ci]
        local_idx = {t: i for i, t in enumerate(cteams)}
        res_team: List[int] = []    # resolved orders, concatenated
        res_label: List[int] = []
        res_offset: List[int] = []  # start of each result in res_team/res_label

        def _add_result(ranked: List[Tuple[str, str]]) -> int:
            res_offset.append(len(res_team))
            for team, tiebreaker in ranked:
                res_team.append(local_idx[team])
                li = label_idx.get(tiebreaker)
                if li is None:
                    li = label_idx[tiebreaker] = len(labels)
                    labels.append(tiebreaker)
                res_label.append(li)
            return len(res_offset) - 1

        probe = _EligibleProbe()
        needs_eligible = np.zeros(len(keys), dtype=bool)
        key_groups = {}
        for ki, key in enumerate(keys):
            group = _teams_in(key & ((1 << n) - 1), cteams)  # name order, as in the standings
            if len(group) == 1:
                _add_result([(group[0], "no_tie")])
                continue
            group_leaders = set(_teams_in(key >> n, cteams))
            try:
                ranked = break_multi_way_tie(group, all_h2h_records, all_div_records, all_conf_records,
                                             all_point_diffs, team_info, probe, probe, group_leaders)
            except _NeedsPlayoffEligible:
                needs_eligible[ki] = True
                key_groups[ki] = (group, group_leaders)
                ranked = []
            _add_result(ranked)

        if key_groups:
            # These ties reach the playoff-eligible rules: resolve per (group, eligible sets).
            run_result = run_result.copy()
            memo: Dict[Tuple[int, int, int], int] = {}
            ctx_runs = np.flatnonzero(needs_eligible[run_result])
            ctx_rows = pos_row[run_start[ctx_runs]]
            for r, ki, east_mask, west_mask in zip(ctx_runs.tolist(), run_result[ctx_runs].tolist(),
                                                   elig_mask[0][ctx_rows].tolist(), elig_mask[1][ctx_rows].tolist()):
                memo_key = (ki, east_mask, west_mask)
                result_id = memo.get(memo_key)
                if result_id is None:
                    eligible = []
                    for cj, mask in ((0, east_mask), (1, west_mask)):
                        lst = eligible_lists[cj].get(mask)
                        if lst is None:
                            lst = eligible_lists[cj][mask] = _teams_in(mask, conf_teams[cj])
                        eligible.append(lst)
                    group, group_leaders = key_groups[ki]
                    result_id = memo[memo_key] = _add_result(break_multi_way_tie(
                        group, all_h2h_records, all_div_records, all_conf_records, all_point_diffs,
                        team_info, eligible[0], eligible[1], group_leaders))
                run_result[r] = result_id

        # Broadcast: standings position p belongs to run r(p); it gets the (p - start of r)-th
        # entry of that run's resolved order.
        src = (np.repeat(np.asarray(res_offset, dtype=np.int64)[run_result] - run_start, run_len)
               + np.arange(len(pos_row)))
        out_row.append(pos_row)
        out_team.append(np.asarray(res_team, dtype=np.int64)[src] + base)
        out_label.append(np.asarray(res_label, dtype=np.int64)[src])
        out_rank.append(pos_rank + 1)
        out_conf.append(np.full(len(pos_row), ci + 1, dtype=np.int8))

    if not out_row:
        import pandas as pd
        return pd.DataFrame([])

    # Row order: scenario, then East before West, then rank (stable sort keeps the last two)
    row = np.concatenate(out_row)
    by_scenario = np.argsort(row, kind='stable')
    row = row[by_scenario]
    team = np.concatenate(out_team)[by_scenario]

    # Integer columns go to DuckDB as-is; team/conference/division/tiebreaker strings are attached
    # there from small lookup lists. Returned as a relation, which dbt-duckdb materializes directly.
    sess.register("__nba_tiebreakers_optimized_cols", {
        "scenario_id": scenario_ids[row],
        "t": (team + 1).astype(np.int16),
        "c": np.concatenate(out_conf)[by_scenario],
        "rank": np.concatenate(out_rank)[by_scenario],
        "tb": (np.concatenate(out_label)[by_scenario] + 1).astype(np.int16),
        "wins": wins[row, team],
    })
    return sess.sql(f"""
        SELECT
            scenario_id,
            {_sql_str_list(idx_teams)}[t] AS team,
            {_sql_str_list(conf_names)}[c] AS conference,
            rank,
            {_sql_str_list([team_info[t]['division'] for t in idx_teams])}[t] AS division,
            {_sql_str_list(labels)}[tb] AS tiebreaker_used,
            wins
        FROM __nba_tiebreakers_optimized_cols
    """)
