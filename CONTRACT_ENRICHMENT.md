# Telegram contract enrichment

The normal monitor appends `설계사`, `시공사`, and `출처` to each unseen new or
changed Telegram notice, before the existing send. Heartbeat, preview, Discord,
Firestore, delivery query credentials/proxy, and scheduling are unchanged.

`G2B_CONTRACT_SERVICE_KEY` is separate from the delivery key. Requests use only
the official contract API's HTTPS search endpoints; there is no proxy, redirect,
retry, or raw request/error logging in the contract client. When evidence is
unique, the source is a 나라장터 contract number from the response. No deep link
is inferred.

Candidates require the same normalized project title (including phase/segment)
and demanding institution. The design search ends at the first known order date;
the works search can extend up to 21 days beyond it, but not beyond the change date.
The title rules recognize only explicit works and design patterns.
A missing or ambiguous record, incomplete search, or service failure yields
`미확인` for that role and does not stop the notice. The search is not exhaustive:
there are 52 seven-day windows per role (newest first, stopping at a match),
at most two pages per role/window, and a shared cap of 300 requests and 300 seconds
from the first lookup.
Older contracts and some title variants will therefore remain unconfirmed.

## Local verification

`python -m unittest discover -s tests -v` runs offline. Install `requests` and
`PyYAML` in the local test environment if needed. Contract responses, sends and
Firestore interactions are mocked.

## Optional official sample check (read-only; not part of local unit tests)

From the worktree, use an already authorized `G2B_CONTRACT_SERVICE_KEY` in the
process environment. With permission to query the sample project, provide a
local UTF-8 `sample-delivery.json` containing one delivery item with
`cntrctDlvrReqNm`, `dminsttNm`, `IntlCntrctDlvrReqDate` and/or `cntrctDlvrReqDate`.
Run the contract adapter directly, not the delivery monitor:

```sh
python -X utf8 -c "import json, os, pathlib, sys; sys.path.insert(0, 'scripts'); from g2b_contract_enrichment import ContractEnricher; item = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')); print(ContractEnricher(os.environ['G2B_CONTRACT_SERVICE_KEY']).footer(item))" sample-delivery.json
```

Compare both companies and contract numbers to known official records locally.
The command does not invoke Telegram, Discord, or Firestore, and does not print
credentials or raw responses. Do not run `--preview` as a dry run; it sends real
Telegram messages when not mocked.
