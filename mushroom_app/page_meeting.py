# -*- coding: utf-8 -*-
"""'주간회의록' (업무일지 메뉴 안의 탭, 관리자 전용 — v1.45.0).

원본: Z:\\김세영\\주간회의록\\2026년 회의록\\YYYY-MM-DD주간회의록.pdf (12/9 전에는 Z:\\김세영\\2026년주간회의)  →  mirror_nas.bat 5g 가 unifarm\\기타일지\\주간회의 로 복사.
판독: 회의록 PDF 는 글자가 든 것과 스캔본이 섞여 있어, 팩스·톡방 사진처럼 매일 08:20·14:20 판독 때 새 파일을 읽어
      app_cache\\meeting\\index.json 에 부서별 줄로 넣는다 (파일 이름 → {d, time, attend, sections, plan, size, …}).
      앱은 이 색인과 원본 PDF 만 본다 (PC 에 PDF 읽는 프로그램이 따로 필요 없다).
규칙: 직원 외 개인 이름은 소속·직함으로만, 직원 개인 사유(건강·가족 등)는 '인원 변동'으로만 옮긴다. 원문은 PDF 로 확인.
"""
import os, re, glob, json, html, datetime as dt
import pandas as pd
import streamlit as st

from . import config as C

WD = "월화수목금토일"
try:                                       # streamlit 1.47 부터 width="stretch" (use_container_width 는 없어질 예정)
    _V = lambda v: tuple(int(x) for x in re.findall(r"\d+", v)[:2])
    _FULL = {"width": "stretch"} if _V(st.__version__) >= (1, 47) else {"use_container_width": True}
except Exception:
    _FULL = {"use_container_width": True}
FILE_RE = re.compile(r"(20\d{2})[-._ ]?(\d{2})[-._ ]?(\d{2})")
DEPTS = ["배양실", "팽이", "팽이 포장실", "새송이", "반가공", "기타"]          # 회의록 양식의 부서 순서
CSS = """<style>
.mt-card{border:1px solid rgba(128,128,128,.28);border-radius:8px;padding:.5rem .8rem .4rem;margin:.3rem 0 .55rem}
.mt-h{font-weight:600;margin-bottom:.15rem}
.mt-card ul{margin:.1rem 0 .2rem 1.1rem;padding:0}.mt-card li{margin:.05rem 0;line-height:1.45}
.mt-card li.sub{margin-left:1.1rem;list-style:circle;opacity:.85}
.mt-plan{border-color:rgba(240,180,40,.6);background:rgba(240,180,40,.08)}
.mt-meta{font-size:.9em;opacity:.75;margin:.1rem 0 .4rem}.mt-card mark{padding:0 .1em}
</style>"""


def folder():
    return os.path.join(C.DATA_DIR, "기타일지", "주간회의")


def index_path():
    return os.path.join(C.CACHE_DIR, "meeting", "index.json")


def _sig():
    out = []
    for p in (index_path(), folder()):
        try:
            out.append(int(os.path.getmtime(p)))
        except OSError:
            out.append(0)
    return tuple(out)


def _file_date(name):
    m = FILE_RE.search(name)
    if not m:
        return ""
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def _norm_line(l):
    if isinstance(l, dict):
        return {"t": str(l.get("t", "")).strip(), "sub": bool(l.get("sub"))}
    return {"t": str(l).strip(), "sub": False}


def _norm_secs(secs):
    out = []
    for s in secs or []:
        if not isinstance(s, dict):          # 묶음 없이 글자열만 온 줄(2026-12-17 판독 때 향후계획을 이렇게 써서 화면이 멈췄음) → '기타' 묶음으로
            s = {"name": "기타", "lines": [s]}
        ls = [x for x in (_norm_line(l) for l in (s.get("lines") or [])) if x["t"]]
        if ls:
            out.append({"name": str(s.get("name", "기타")).strip() or "기타", "lines": ls})
    return out


@st.cache_data(max_entries=2, show_spinner=False)
def _load(sig):
    """→ {"meetings": [회의(최근 먼저)], "pending": [아직 안 읽은 PDF], "updated": 색인 고친 시각}"""
    try:
        with open(index_path(), encoding="utf-8") as f:
            idx = json.load(f)
    except (OSError, ValueError):
        idx = {}
    items = idx.get("items", {}) if isinstance(idx, dict) else {}
    on_disk = {}
    for p in glob.glob(os.path.join(folder(), "*.pdf")):
        n = os.path.basename(p)
        if not n.startswith("~$"):
            on_disk[n] = p
    meetings, pending = [], []
    for name, r in items.items():
        d = r.get("d") or _file_date(name)
        if not d:
            continue
        p = on_disk.get(name)
        changed = bool(p and r.get("size") and os.path.getsize(p) != r.get("size"))
        meetings.append({"file": name, "path": p, "d": d, "time": r.get("time", ""), "place": r.get("place", ""), "kind": r.get("kind", "주간회의"),
                         "agenda": r.get("agenda", ""), "attend": list(r.get("attend", [])), "n": r.get("n"), "attend_note": r.get("attend_note", ""),
                         "sections": _norm_secs(r.get("sections")), "plan": _norm_secs(r.get("plan")), "note": r.get("note", ""),
                         "pages": r.get("pages"), "changed": changed})
    for name, p in on_disk.items():
        if name not in items:
            pending.append({"file": name, "path": p, "d": _file_date(name), "mtime": os.path.getmtime(p)})
    meetings.sort(key=lambda m: m["d"], reverse=True)
    pending.sort(key=lambda m: m["d"] or "", reverse=True)
    return {"meetings": meetings, "pending": pending, "updated": idx.get("updated", "") if isinstance(idx, dict) else ""}


def load():
    return _load(_sig())


def _dlabel(d):
    x = dt.date.fromisoformat(d)
    return f"{x.year}년 {x.month}/{x.day} ({WD[x.weekday()]})"


def _hl(t, q):
    s = html.escape(t)
    if q:
        s = re.sub("(" + re.escape(html.escape(q)) + ")", r"<mark>\1</mark>", s, flags=re.I)
    return s


def _sec_html(s, q, plan=False):
    lis = "".join(f'<li class="{"sub" if l["sub"] else ""}">{_hl(l["t"], q)}</li>' for l in s["lines"])
    head = ("향후계획 · " if plan else "") + s["name"]
    return f'<div class="mt-card{" mt-plan" if plan else ""}"><div class="mt-h">{html.escape(head)}</div><ul>{lis}</ul></div>'


def _missing_weeks(meetings, pending, today):
    """첫 회의록이 있는 주부터 지난주까지, 회의록(읽은 것·읽기 대기)이 하나도 없는 주의 월요일."""
    days = [dt.date.fromisoformat(m["d"]) for m in meetings] + [dt.date.fromisoformat(p["d"]) for p in pending if p["d"]]
    if not days:
        return []
    have = {d - dt.timedelta(days=d.weekday()) for d in days}
    w, last = min(have), today - dt.timedelta(days=today.weekday() + 7)
    out = []
    while w <= last:
        if w not in have:
            out.append(w)
        w += dt.timedelta(days=7)
    return out


def _lines(meetings, dept, q):
    """부서·낱말로 줄을 모은다 (부서별 흐름·찾기용). 딸린 줄은 윗줄과 같이 본다."""
    rows = []
    for m in meetings:
        for part, secs in (("회의내용", m["sections"]), ("향후계획", m["plan"])):
            if dept == "향후계획" and part != "향후계획":
                continue
            for s in secs:
                if dept not in ("전체", "향후계획") and s["name"] != dept:
                    continue
                head = ""
                for l in s["lines"]:
                    if not l["sub"]:
                        head = l["t"]
                    text = l["t"] if not l["sub"] else f"{head} — {l['t']}" if head else l["t"]
                    if q and q.lower() not in text.lower():
                        continue
                    rows.append({"회의": m["d"], "요일": WD[dt.date.fromisoformat(m["d"]).weekday()], "부서": s["name"], "내용": text, "칸": part})
    return rows


def _pdf_box(m, key):
    p = m.get("path")
    if not p or not os.path.exists(p):
        st.caption("원본 PDF 사본이 폴더에 없습니다 (다음 자동 갱신 때 복사됩니다).")
        return
    c1, c2 = st.columns([1, 3])
    try:
        with open(p, "rb") as fh:
            data = fh.read()
    except OSError as e:
        st.caption(f"원본을 열지 못했습니다: {e}")
        return
    c1.download_button("⬇ 원본 PDF", data, file_name=m["file"], mime="application/pdf", key=f"{key}_dl")
    if c2.toggle("원본 펼쳐 보기", key=f"{key}_pv"):
        try:
            st.pdf(data, height=720)
        except Exception:
            st.caption("PDF 미리보기 구성 요소가 없어 내려받아 보세요.")


def _meeting(m, q, key):
    who = ", ".join(m["attend"])
    n = f" · 총 {m['n']}명" if m.get("n") else ""
    meta = f"{html.escape(m['time'])} · {html.escape(m['place'])}{n}<br>참석: {html.escape(who)}"
    if m["attend_note"]:
        meta += f"<br>{html.escape(m['attend_note'])}"
    if m["agenda"]:
        meta += f"<br>안건: {html.escape(m['kind'])} — {html.escape(m['agenda'])}"
    st.markdown(f'<div class="mt-meta">{meta}</div>', unsafe_allow_html=True)
    secs = sorted(m["sections"], key=lambda s: DEPTS.index(s["name"]) if s["name"] in DEPTS else len(DEPTS))
    if secs:
        cols = st.columns(2) if len(secs) > 1 else [st.container()]
        for i, s in enumerate(secs):
            cols[i % len(cols)].markdown(_sec_html(s, q), unsafe_allow_html=True)
    else:
        st.caption("본문에 적힌 내용이 없습니다.")
    for s in m["plan"]:
        st.markdown(_sec_html(s, q, plan=True), unsafe_allow_html=True)
    if m["note"]:
        st.caption("옮긴 사람 메모: " + m["note"])
    if m["changed"]:
        st.caption("⚠️ 읽은 뒤에 원본 PDF 가 바뀌었습니다 — 다음 판독 때 다시 읽습니다.")
    _pdf_box(m, key)


def render_tab(key="mt"):
    D = load()
    M, P = D["meetings"], D["pending"]
    st.markdown(CSS, unsafe_allow_html=True)
    st.caption("Z:\\김세영\\주간회의록\\2026년 회의록 의 회의록 PDF 를 부서별 줄로 옮겨 놓았습니다. 새 회의록은 매일 09:00·15:00 갱신 때 복사되고 08:20·14:20 판독 때 읽습니다. "
               "직원이 아닌 사람 이름은 소속으로, 직원 개인 사유는 '인원 변동'으로만 옮겼습니다 — 원문은 회의마다 아래 '원본 PDF'.")
    if not M and not P:
        st.info(f"아직 회의록이 없습니다. 사본 폴더: `{folder()}`")
        return
    today = dt.date.today()
    miss = _missing_weeks(M, P, today)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("회의록", f"{len(M)}건", help="읽어서 화면에 실은 회의록")
    k2.metric("가장 최근", _dlabel(M[0]["d"])[6:] if M else "-")
    k3.metric("읽기 대기", f"{len(P)}건", help="폴더에는 있는데 아직 옮기지 않은 PDF — 다음 08:20·14:20 판독 때 읽습니다")
    k4.metric("회의록 없는 주", f"{len(miss)}주", help="첫 회의록이 있는 주부터 지난주까지, 회의록 파일이 없는 주 (연휴·월간회의 대체 포함)")

    c1, c2 = st.columns([1, 2])
    names = [d for d in DEPTS if any(s["name"] == d for m in M for s in m["sections"] + m["plan"])]
    extra = sorted({s["name"] for m in M for s in m["sections"] + m["plan"]} - set(DEPTS))
    dept = c1.selectbox("부서", ["전체"] + names + [x for x in extra if x != "공통"] + ["향후계획"], key=f"{key}_dept",
                        help="부서를 고르면 그 부서 줄만 회의 날짜순으로 이어 봅니다")
    q = c2.text_input("회의록에서 찾기", key=f"{key}_q", placeholder="예: 지하수, 권지, LED, ISO").strip()

    if dept != "전체" or q:
        rows = _lines(M, dept, q)
        if not rows:
            st.info("조건에 맞는 줄이 없습니다.")
        else:
            T = pd.DataFrame(rows).sort_values("회의", ascending=False, kind="stable")
            st.dataframe(T, hide_index=True, **_FULL, height=min(640, 38 + 35 * len(T)),
                         column_config={"회의": st.column_config.TextColumn(width=95), "요일": st.column_config.TextColumn(width=40),
                                        "부서": st.column_config.TextColumn(width=95), "내용": st.column_config.TextColumn(width=620),
                                        "칸": st.column_config.TextColumn(width=75)})
            st.caption(f"{T['회의'].nunique()}번의 회의에서 {len(T)}줄. 딸린 줄은 '윗줄 — 딸린 줄'로 붙여 보여 줍니다.")
    else:
        for i, m in enumerate(M):
            n_lines = sum(len(s["lines"]) for s in m["sections"] + m["plan"])
            with st.expander(f"{_dlabel(m['d'])} · {m['kind']} · {n_lines}줄", expanded=(i == 0)):
                _meeting(m, q, f"{key}_{m['d']}")

    if P:
        st.markdown("**읽기 대기** — 폴더에 새로 들어온 회의록 (원본은 바로 볼 수 있습니다)")
        for p in P:
            with st.expander(f"{_dlabel(p['d']) if p['d'] else p['file']} · 아직 옮기지 않음"):
                _pdf_box({"path": p["path"], "file": p["file"]}, f"{key}_p_{p['file']}")
    if miss:
        st.caption("회의록 파일이 없는 주(월요일 날짜): " + ", ".join(f"{w.month}/{w.day}" for w in miss) + " — 연휴였거나, 회의가 없었거나, 회의록이 폴더에 안 올라온 주입니다.")
    st.caption(f"사본 폴더 `{folder()}` · 마지막 판독 {D['updated'] or '-'}")
