with
    cte_wins as (
        select winning_team, count(*) as wins
        from {{ ref("nfl_latest_results") }}
        where not is_tie
        group by all
    ),

    cte_losses as (
        select losing_team, count(*) as losses
        from {{ ref("nfl_latest_results") }}
        where not is_tie
        group by all
    ),

    cte_ties as (
        select team, count(*) as ties
        from
            (
                select home_team as team from {{ ref("nfl_latest_results") }} where is_tie
                union all
                select visiting_team as team from {{ ref("nfl_latest_results") }} where is_tie
            ) tied_games
        group by all
    )

select
    t.team as team,
    coalesce(w.wins, 0) as wins,
    coalesce(l.losses, 0) as losses,
    coalesce(ti.ties, 0) as ties
from {{ ref("nfl_teams") }} t
left join cte_wins w on w.winning_team = t.team
left join cte_losses l on l.losing_team = t.team
left join cte_ties ti on ti.team = t.team
