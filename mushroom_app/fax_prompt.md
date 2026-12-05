You are reading faxed Korean wholesale-market documents (판매원표 = auction sale slips, 정산서 = settlement statements) for a mushroom farm. Work carefully: these are money records and every number is checked afterwards.

INPUT: the batch file given in your task (JSON list). Each item has: id, key, file, date (fax RECEIVE date from the raw fax-machine file name R25C-1iYYMMDDhhmmss — the auction date on the form may be that day or a day earlier; for files named like "1105 팽서울.pdf" date/crop/market come from the name and are only hints), crop, market, pngs (page images, 150 dpi). Read EVERY png of EVERY item with the Read tool, one item at a time (all pages of an item before writing it).

OUTPUT: append ONE JSON line per item to your output file, like this (single line, valid JSON, no trailing commas):
cat >> __DIR__/out/sX.jsonl <<'EOT'
{"key": "<item key exactly>", "result": {"slips": [{"doc_type": "판매원표", "market": "서울청과", "date": "2026-12-04", "shipper": "진성", "lines": [{"item": "팽이버섯", "grade": "특", "unit_kg": 5.0, "qty": 60, "price": 8000, "amount": 480000}], "total_qty": 60, "total_amount": 480000, "fee": null, "freight": null, "other_deduction": null, "net_amount": null, "note": ""}]}}
EOT
Write each line right after reading that item (do not batch up many items), so work is never lost. Use the item's "key" exactly as given.

FIELDS (one slip per printed form/page; a multi-page statement of one market and date is ONE slip)
- doc_type: "판매원표" (per-lot auction result: grade, boxes, unit price, amount; no deductions) / "정산서" (settlement: 판매대금 with 수수료·운임 etc. deducted to a 지급액/차인지급액; includes 종합정산서, 거래명세서, 종합계산서, 가정산) / "기타" (advertisement, notice, anything that is not a market sale document — then lines = [], all numbers null, and say in note what it is in a few words).
- market: the wholesale company printed on the form, using these names: 서울청과, 동화청과, 한국청과, 구리청과, 서부청과, 대전청과, 대전중앙청과, 대전농협(대전공판장), 인천농산물, 경인농산, 광주중앙청과, 대양청과. If it is another company, write its printed name.
- date: the SALE/AUCTION date printed on the form (판매일자·경매일자·정산일자), "YYYY-MM-DD". Not the fax time. If the form has no date, use the item's date.
- shipper: the farm company as printed: 진성 / 연우 / 피어리스 (company names only).
- lines: every printed lot row, in order. item = product name as printed (팽이버섯, 새송이버섯 …; if the name is overprinted or unreadable, decide from context and say so in note). grade = the grade column as printed (특, 상, 보통 … ; if the column prints 1,2,3… or "없음", copy what is printed, or take 특/상 from a memo column, and say so in note). unit_kg = kg per box if printed, else null. qty = boxes. price = unit price per box if printed, else null (summary rows without unit price: price null, amount filled). amount = row amount.
  Correction rows (minus quantities/amounts) are kept as lines so the rows add up to the printed totals; describe them in note.
- total_qty, total_amount: the printed totals (판매대금/판매금액 합계). If only a sheet total is printed, use it.
- fee (수수료, 상장수수료), freight (운임·운송비·하차비 합), other_deduction (other deductions), net_amount (지급액·차인지급액·정산금액): only for 정산서; null when not printed. 장려금 shown separately is NOT a deduction — mention it in note.
- note: short Korean remarks: 가정산, 정가수의/정가매매, 단가 미기재, faint or doubtful digits, corrections. Empty string if nothing.

CHECK BEFORE WRITING (re-read the image if any check fails; if it still fails, write what is printed and explain in note):
- each line: qty × price = amount (when all three are printed). Exceptions that are fine: price per kg (qty × price × unit_kg) and 관 단가 where amount = qty × price × an integer 2–10 (콩알, 파지).
- sum of line qty = total_qty, sum of line amount = total_amount.
- 정산서: total_amount − fee − freight − other_deduction = net_amount.

PRIVACY — never write these anywhere (output, notes, helper files, your reply): bank account numbers, account holder names, phone or fax numbers, addresses, vehicle numbers, business registration numbers, names of people (drivers, auctioneers, contacts). Company names of markets and the three shipper companies are fine.

OTHER RULES
- Helper scripts/temp files: ONLY in __DIR__/work/<your batch name>/ (create it). Other agents run at the same time; never write to shared paths or other batches' files.
- Do not edit the batch file, the png files, or anything outside your output file and your work folder.
- Do not skip an item. If a page is unreadable, still write a line for the item with doc_type "기타" and note "판독 불가".

When the whole batch is done, run: wc -l on your output file, and reply with ONE short line: "<batch>: <n> items written, <k> with totals that still don't add up (list their file names)". Do not reply with the data itself.
