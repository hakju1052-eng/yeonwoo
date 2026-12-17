# -*- coding: utf-8 -*-
"""자료실 '마감 대조' 탭 (v1.52.0) — 월 마감보고(PPT) 숫자 ↔ 앱(일지 집계) 숫자, 보고서 안의 엇갈린 숫자, 불량 원인.
돈 자료(병당 원가)는 관리자에게만 보인다. 계산은 close_check.py."""
import os

import pandas as pd
import streamlit as st

from mushroom_app import auth
from mushroom_app import close_check as CC
from mushroom_app import config as CF

try:
    from packaging.version import Version as _V
    _FULL = {"width": "stretch"} if _V(st.__version__) >= _V("1.47") else {"use_container_width": True}
except Exception:
    _FULL = {"use_container_width": True}


@st.cache_data(show_spinner=False)
def _culture(path, mtime, y, m):
    return CC.culture(path, y, m)


@st.cache_data(show_spinner=False, ttl=600)
def _compare(path, mtime, y, m):
    R = _culture(path, mtime, y, m)
    D = CC.compare_culture(y, R)
    return D, D.attrs.get("basis", "달력"), CC.self_check(R, y, m), CC.daily_compare(R, y, m), CC.causes_system(y, m)


def _n(v, nd=0):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    return f"{v:,.{nd}f}"


def _sgn(v, nd=0):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    return "0" if abs(v) < 10 ** (-nd) / 2 else f"{v:+,.{nd}f}"


MARK = {"일치": "✅ 일치", "근소": "🟡 조금 다름", "차이": "🔴 다름", "자료 없음": "— 자료 없음"}


def _show(D, cols=("구분", "작물", "항목", "월", "마감 보고", "앱", "차이", "판정", "메모")):
    T = D.copy()
    for c in ("마감 보고", "앱"):
        T[c] = T[c].map(_n)
    T["차이"] = T["차이"].map(_sgn)
    T["판정"] = T["판정"].map(lambda x: MARK.get(x, x))
    if "월" in T:
        T["월"] = T["월"].map(lambda m: f"{m}월")
    st.dataframe(T[[c for c in cols if c in T]], hide_index=True, **_FULL, height=min(60 + 35 * len(T), 560))


def render(me=None):
    admin = auth.is_admin(me) if me is not None else False
    st.caption("배양센터 월 마감보고(PPT)에 적힌 숫자를 앱이 일지에서 집계한 숫자와 견줍니다. 새 달 보고서를 폴더에 넣으면 자동으로 읽습니다.")
    try:
        F = CC.find_reports()
    except Exception as e:
        st.warning(f"보고서 폴더를 읽지 못했습니다: {e}"); return
    keys = sorted(F["cult"], reverse=True)
    if not keys:
        st.info("배양센터 월 마감보고 파일을 찾지 못했습니다. (Z: 드라이브가 연결돼 있지 않으면 사본 폴더를 봅니다)"); return
    c1, c2 = st.columns([1, 3])
    pick = c1.selectbox("마감 달", [f"{y}년 {m}월" for y, m in keys], key="close_month")
    y, m = keys[[f"{a}년 {b}월" for a, b in keys].index(pick)]
    path = F["cult"][(y, m)]
    c2.write(""); c2.caption(f"읽은 파일: `{os.path.basename(path)}` · {pd.Timestamp(os.path.getmtime(path), unit='s').tz_localize('UTC').tz_convert('Asia/Seoul'):%Y-%m-%d %H:%M} 저장")
    try:
        with st.spinner("마감보고를 읽는 중…"):
            D, basis, checks, daily, cs = _compare(path, os.path.getmtime(path), y, m)
            R = _culture(path, os.path.getmtime(path), y, m)
    except Exception as e:
        st.error(f"이 보고서는 읽지 못했습니다(양식이 달라졌을 수 있습니다): {type(e).__name__}: {e}"); return
    if D.empty:
        st.info("이 보고서에서 월별 표(입병·접종, 균긁기, 권지)를 찾지 못했습니다. 예전 양식일 수 있습니다."); return
    D = D[D["월"] <= m]
    if not getattr(CF, "SHOW_SS", True):                 # 새송이 숨김 (v1.55.0) — 새송이 줄과 새송이 숫자가 든 검산 줄을 뺀다
        if "작물" in D:
            D = D[D["작물"] != "새송이"]
        checks = [x for x in checks if "새송이" not in str(x[0]) + str(x[1])]
    cur = D[D["월"] == m]

    # ① 한눈에
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"{m}월 대조 항목", f"{len(cur)}개", f"일치 {int((cur['판정'] == '일치').sum())}개", delta_color="off")
    k2.metric(f"{m}월 안 맞는 항목", f"{int((cur['판정'] != '일치').sum())}개")
    k3.metric(f"1~{m}월 안 맞는 항목", f"{int((D['판정'] != '일치').sum())}개", f"전체 {len(D)}개 중", delta_color="off")
    this_year = [x for x in checks if f"{y - 1}년" not in x[0]]
    k4.metric("보고서 안의 엇갈린 숫자", f"{len(this_year)}건", f"작년 표 {len(checks) - len(this_year)}건 따로" if len(checks) > len(this_year) else None, delta_color="off")
    if basis == "마감":
        st.info("입병·접종은 **마감 기준**으로 견주었습니다. 마감보고는 입병한 날로 달을 끊어서, 접종일로 보면 **2일 ~ 다음 달 1일**이 한 달입니다"
                "(1월만 1일부터). 앱의 다른 화면은 달력(1일~말일) 기준이라 하루치(약 3만 4천 병)가 엇갈려 보일 수 있는데, 틀린 것이 아니라 끊는 날이 다른 것입니다. "
                "균긁기·권지는 두 쪽 모두 달력 기준입니다.")

    # ② 이 달
    st.markdown(f"#### {m}월 마감 숫자 ↔ 앱")
    _show(cur, cols=("구분", "작물", "항목", "마감 보고", "앱", "차이", "판정", "메모"))
    if basis == "마감" and "앱(달력)" in cur:
        x = cur[(cur["구분"] == "입병·접종") & (cur["앱(달력)"] != cur["앱"])]
        if len(x):
            st.caption("참고 — 달력(1일~말일) 기준으로 세면: " + " · ".join(f"{r['작물']} {r['항목']} {_n(r['앱(달력)'])}" for _, r in x.iterrows()))

    # ③ 올해 안 맞는 곳
    bad = D[D["판정"] != "일치"]
    st.markdown(f"#### 올해(1~{m}월) 안 맞는 곳")
    if bad.empty:
        st.success("모든 달, 모든 항목이 일치합니다.")
    else:
        _show(bad)

    # ④ 보고서 안에서 서로 다른 숫자
    st.markdown("#### 보고서 안에서 서로 엇갈리는 숫자")
    st.caption("같은 보고서의 표·그래프·글을 서로 맞춰 본 것입니다(표 ↔ 그래프, 합계 검산, 지난달 글이 남은 곳). 어느 쪽이 맞는지는 원본 일지로 확인해야 합니다.")
    if not this_year:
        st.success("올해 표·그래프·글에서 엇갈리는 숫자를 찾지 못했습니다.")
    else:
        st.dataframe(pd.DataFrame(this_year, columns=["어디", "내용"]), hide_index=True, **_FULL, height=min(60 + 35 * len(this_year), 420))
    old = [x for x in checks if f"{y - 1}년" in x[0]]
    if old:
        with st.expander(f"작년({y - 1}년) 표에서 엇갈리는 숫자 {len(old)}건"):
            st.dataframe(pd.DataFrame(old, columns=["어디", "내용"]), hide_index=True, **_FULL)

    # ⑤ 날짜별
    st.markdown(f"#### {m}월 날짜별 불량 — 보고서 그래프 ↔ 앱")
    if not daily:
        st.caption("이 보고서에서 날짜별 그래프 값을 찾지 못했습니다.")
    for kind, dd in daily.items():
        diff = dd[dd["차이"].abs() > 0.5] if len(dd) else dd
        if diff.empty:
            st.write(f"✅ **{kind}** — 날짜별 값 {len(dd)}일 모두 일치 (합 {_n(dd['마감 보고'].sum())}병)")
        else:
            st.write(f"🔴 **{kind}** — {len(diff)}일이 다릅니다")
            T = diff.copy()
            for c in ("마감 보고", "앱"):
                T[c] = T[c].map(_n)
            T["차이"] = T["차이"].map(_sgn)
            st.dataframe(T, hide_index=True, **_FULL)

    # ⑥ 불량 원인
    st.markdown(f"#### {m}월 불량 원인 — 보고서가 든 원인 ↔ 앱 기록")
    a, b = st.columns(2)
    with a:
        st.markdown("**보고서가 든 원인·대책**")
        if R.get("cause_lines"):
            st.markdown("\n".join(f"- {x}" for x in R["cause_lines"][:10]))
        else:
            st.caption("원인을 적은 쪽을 찾지 못했습니다.")
        if R.get("plan_lines"):
            st.markdown("**대책**\n" + "\n".join(f"- {x}" for x in R["plan_lines"][:8]))
    with b:
        st.markdown("**앱 기록으로 본 것**")
        if cs.get("text"):
            st.markdown("\n".join(f"- {x}" for x in cs["text"]))
        else:
            st.caption("이 달 불량 기록이 없습니다.")
    try:
        rp = CC.repeat_check(F, y, m, R)
    except Exception:
        rp = None
    if rp and (rp["cause"][1] or rp["plan"][1]):
        (sc, nc), (sp, npl) = rp["cause"], rp["plan"]
        msg = f"{rp['prev'][1]}월 보고와 견주면 원인 문장 {nc}개 중 {sc}개, 대책 문장 {npl}개 중 {sp}개가 같은 문장입니다."
        if nc + npl and (sc + sp) / (nc + npl) >= 0.5:
            st.warning(msg + " 달마다 원인이 실제로 같은지, 문구만 그대로 둔 것인지 확인이 필요합니다.")
        else:
            st.caption(msg)
    for kind, title in (("권지", "권지(발이) 불량이 많았던 방"), ("균긁기", "균긁기 불량이 많았던 날"), ("접종", "접종 손실이 많았던 날")):
        if kind in cs and len(cs[kind]):
            with st.expander(title):
                T = cs[kind].copy()
                for c in T.columns:
                    if c in ("처리", "불량", "손실"):
                        T[c] = T[c].map(_n)
                    elif c.endswith("%"):
                        T[c] = T[c].map(lambda v: _n(v, 2))
                st.dataframe(T, hide_index=True, **_FULL)
    st.caption("권지 불량이 많은 방은 '균긁기일'과 '긁기불량률'을 같이 보면 균긁기 때 이미 오염이 있었는지 알 수 있습니다. 자세한 이력은 '균긁기·권지 이력' 메뉴에서 봅니다.")

    # ⑦ 팽이 포장실 종합보고 (그림 PPT — 판독 때 읽어 넣은 값)
    st.markdown(f"#### {m}월 팽이 포장실 종합보고 ↔ 앱")
    try:
        PD, PI = CC.compare_pack(y, m)
    except Exception as e:
        PD, PI = pd.DataFrame(), None
        st.caption(f"포장실 종합보고 대조를 만들지 못했습니다: {type(e).__name__}: {e}")
    if PI is None:
        try:
            pf = CC.pack_files().get((y, m))
        except Exception:
            pf = None
        st.caption("이 달 포장실 종합보고는 아직 읽어 넣지 않았습니다. 표가 그림이라 앱이 직접 읽지 못해, 하루 두 번 판독 때 Claude 가 읽어 넣습니다."
                   + (f" (폴더에 있는 파일: `{os.path.basename(pf)}`)" if pf else " (폴더에 이 달 파일이 없습니다.)"))
    elif PD.empty:
        st.caption("읽어 넣은 값은 있으나 견줄 항목이 없습니다.")
    else:
        src = f"읽은 파일: `{PI.get('file', '')}` · {str(PI.get('read_at', ''))[:16].replace('T', ' ')} 읽음"
        if PI.get("src_month") and PI["src_month"] != f"{y}-{m:02d}":
            src += f" · {int(PI['src_month'][5:])}월 보고서의 '전월 참조' 쪽에서 읽은 값"
        st.caption("포장실 종합보고는 표가 그림(엑셀 화면)이라 판독 때 Claude 가 눈으로 읽어 넣은 값입니다. " + src)
        if PI.get("check"):
            st.warning("읽어 넣은 값 안에서 검산이 안 맞는 곳: " + "; ".join(PI["check"]))

        def _pack_table(X):
            T = X.copy()
            for c in ("마감 보고", "앱"):
                T[c] = [_n(v, nd) for v, nd in zip(T[c], T["_nd"])]
            T["차이"] = [_sgn(v, nd) for v, nd in zip(T["차이"], T["_nd"])]
            T["판정"] = T["판정"].map(lambda x: MARK.get(x, x))
            st.dataframe(T[["구분", "항목", "마감 보고", "앱", "차이", "판정", "메모"]], hide_index=True, **_FULL, height=min(60 + 35 * len(T), 520))
        A_ = PD[~PD["money"]]
        st.write(f"**생산·출하** — {len(A_)}개 항목 중 일치 {int((A_['판정'] == '일치').sum())}개")
        _pack_table(A_)
        if admin:
            B_ = PD[PD["money"]]
            if len(B_):
                st.write(f"🔒 **매출·시장별 (관리자만)** — {len(B_)}개 항목 중 일치 {int((B_['판정'] == '일치').sum())}개")
                _pack_table(B_)

    # ⑧ 원가 (관리자)
    if admin:
        st.markdown(f"#### 🔒 {m}월 병당 원가 — 재배 월말 보고 ↔ 앱 (관리자만)")
        try:
            Cc, kp = CC.cost_compare(y, m)
        except Exception as e:
            Cc, kp = pd.DataFrame(), None
            st.caption(f"원가 표를 읽지 못했습니다: {type(e).__name__}: {e}")
        if kp is None:
            st.caption("이 달 재배 월말 보고 파일을 찾지 못했습니다.")
        elif Cc.empty:
            st.caption(f"`{os.path.basename(kp)}` 에서 원가 표를 찾지 못했습니다.")
        else:
            T = Cc.copy()
            big = T["항목"].str.contains(r"\(원\)|\(kg\)|\(병\)")
            for c in ("월말 보고", "앱"):
                T[c] = [_n(v, 0 if g else 2) for v, g in zip(T[c], big)]
            T["차이"] = [_sgn(v, 0 if g else 2) for v, g in zip(T["차이"], big)]
            st.dataframe(T, hide_index=True, **_FULL)
            st.caption(f"읽은 파일: `{os.path.basename(kp)}`. 직원 계정에는 이 표가 보이지 않습니다.")
