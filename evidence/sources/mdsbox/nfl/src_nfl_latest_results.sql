from nfl_latest_results
union all
-- placeholder row; values line up by position with nfl_latest_results columns
-- (game_id, week_number, home_team, home_team_score, visiting_team,
-- visiting_team_score, winning_team, losing_team, is_tie, include_actuals,
-- neutral_site, margin, game_result, margin_1)
select 0,0,0,0,0,0,0,0,false,0,0,0,0,0