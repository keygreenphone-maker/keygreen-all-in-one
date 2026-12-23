import datetime as dt,os
from urllib.parse import unquote
import design_contract_sync as s
for r in s.fetch_week(dt.date(2026,6,29), unquote(os.environ['KEY'].strip())):
    if '숙등' in r[1]: print('ONE|',r)
