with
    cte_inner as (
        select
            s.id as game_id,
            s.week as week_number,
            s.hometm as home_team,
            case
                when s.hometm = r.winner then r.winner_pts else r.loser_pts
            end as home_team_score,
            s.vistm as visiting_team,
            case
                when s.vistm = r.winner then r.winner_pts else r.loser_pts
            end as visiting_team_score,
            -- the feed still names a "winner" on a tie (e.g. 2026 wk5 NYG @ WSH 27-27),
            -- so null it out; a null winning_team means the game ended tied
            case when r.tie_flag = 0 then r.winner end as winning_team,
            case when r.tie_flag = 0 then r.loser end as losing_team,
            r.tie_flag = 1 as is_tie,
            {{ var("include_actuals") }} as include_actuals,
            s.neutral as neutral_site,
            r.winner_pts - r.loser_pts as margin
        from {{ ref("nfl_raw_schedule") }} s
        left join
            {{ ref("nfl_raw_results") }} r
            on r.wk = s.week
            and (s.vistm = r.winner or s.vistm = r.loser)
        where home_team_score is not null
        group by all
    ),
    cte_outer as (
        select
            *,
            case
                when visiting_team_score > home_team_score
                then 1
                when visiting_team_score = home_team_score
                then 0.5
                else 0
            end as game_result,
            abs(visiting_team_score - home_team_score) as margin
        from cte_inner
    )
select
    *
from cte_outer
