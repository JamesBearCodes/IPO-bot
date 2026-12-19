import re

with open('database.py', 'r') as f:
    text = f.read()

# I will find the definitions and remove them
lines = text.split('\n')
out = []
skip = False
for line in lines:
    if line.startswith('async def add_study_time(') or line.startswith('async def add_study_points(') or \
       line.startswith('async def create_focus_session(') or line.startswith('async def end_focus_session(') or \
       line.startswith('async def get_active_focus_session(') or line.startswith('async def add_daily_minutes(') or \
       line.startswith('async def get_today_seconds(') or line.startswith('async def get_user_streak(') or \
       line.startswith('async def create_study_report(') or line.startswith('async def mark_report_resolved(') or \
       line.startswith('async def delete_focus_log(') or line.startswith('async def decrement_study_points(') or \
       line.startswith('async def get_recent_reports(') or line.startswith('async def get_study_leaderboard(') or \
       line.startswith('async def get_deletion_log('):
        skip = True
    elif skip and line.startswith('async def ') and not line.startswith('async def '):
        pass # just checking
    if skip and line == '':
        pass # still skipping if next is blank? No we need to wait for a new definition without skipping.
    
    # Actually regex would be easier

