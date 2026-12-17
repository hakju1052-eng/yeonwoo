# -*- coding: utf-8 -*-
"""월간 보고서 진단 (v1.51.0).
자료에서 ① 지표 판정표 ② 잘된 점·문제점·위험 ③ 원인 분석용 표 ④ 다음 달 과제를 뽑는다. 그림은 report_pro.py 가 그린다.
- 판정: 기준값(config.RULES)이 있으면 기준 이내 = 양호, 기준의 2배 이내 = 주의, 그 밖 = 경고.
        기준이 없으면 직전 12개월 평균·표준편차로 z ≤ −1.5 = 주의, ≤ −2.0 = 경고 (나쁜 쪽으로 벗어난 것만).
- 돈 자료(단가·매출·원가)는 money=True 로 표시해 '회의용'에서는 뺀다.
- 원인 문구는 자료에서 확인되는 사실(집중도·같은 배치의 앞 공정 수치)만 적고, 추정은 '가능성'·'확인'으로 적는다.
"""
import re
import numpy as np
import pandas as pd
from . import config as C

GOOD, WARN, BAD, INFO, NA = "양호", "주의", "경고", "참고", "—"
W_OPS, W_CULT, W_PACK, W_SS, W_EQ, W_RET, W_MGT = "팽이 재배", "배양실·종균", "포장실", ("새송이·전환 재배사" if C.SHOW_SS else "제2농장(전환 재배사)"), "설비·전산", "입병·살균", "총무·경영"


def prev_month(month, n=1):
    y, m = map(int, month.split("-"))
    m -= n
    while m <= 0:
        m += 12; y -= 1
    return f"{y}-{m:02d}"


def num(v):
    try:
        v = float(v)
    except Exception:
        return None
    return None if np.isnan(v) else v


def fmt(v, nd=1, unit=""):
    v = num(v)
    return NA if v is None else f"{v:,.{nd}f}{unit}"


def sg(v, nd=1, unit=""):
    v = num(v)
    return NA if v is None else f"{v:+,.{nd}f}{unit}"


def md(d):
    d = pd.to_datetime(d, errors="coerce")
    return "" if pd.isna(d) else f"{d.month}/{d.day}"


def _ms(s):
    return pd.to_datetime(s, errors="coerce").dt.strftime("%Y-%m")


def _row(df, m, col="월"):
    if df is None or len(df) == 0 or col not in df:
        return {}
    r = df[df[col].astype(str) == m]
    return r.iloc[0].to_dict() if len(r) else {}


def judge(cur, hist, better, thr=None):
    cur = num(cur)
    if cur is None:
        return NA
    if thr is not None:
        return GOOD if cur <= thr else WARN if cur <= thr * 2 else BAD
    h = [x for x in (num(v) for v in hist) if x is not None]
    if len(h) < 4:
        return INFO
    mu, sd = float(np.mean(h)), float(np.std(h, ddof=1))
    if sd <= 0:
        return INFO
    z = (cur - mu) / sd * (1 if better == "hi" else -1)
    zb, zw = C.RULES.get("z_bad", 2.0), C.RULES.get("z_warn", 1.5)
    return BAD if z <= -zb else WARN if z <= -zw else GOOD


def tank_table(S):
    """균긁기 줄(탱크 칸 '8,10' 식)을 탱크 번호별로: 그 탱크가 들어간 날의 처리·불량 합(참여 기준)과 혼자 쓴 날(단독)."""
    rows = {}
    for _, r in S.iterrows():
        tk = str(r.get("탱크") or "").replace(" ", "")
        if not tk or tk in ("None", "nan", "NaN"):
            continue
        parts = [x for x in re.split(r"[,/·]", tk) if x]
        for t in parts:
            d = rows.setdefault(t, {"일수": 0, "처리": 0.0, "불량": 0.0, "단독일수": 0, "단독처리": 0.0, "단독불량": 0.0})
            d["일수"] += 1; d["처리"] += num(r.get("처리")) or 0; d["불량"] += num(r.get("불량")) or 0
            if len(parts) == 1:
                d["단독일수"] += 1; d["단독처리"] += num(r.get("처리")) or 0; d["단독불량"] += num(r.get("불량")) or 0
    if not rows:
        return pd.DataFrame()
    T = pd.DataFrame.from_dict(rows, orient="index").rename_axis("탱크").reset_index()
    T["불량률%"] = np.where(T["처리"] > 0, T["불량"] / T["처리"] * 100, np.nan)
    T["단독불량률%"] = np.where(T["단독처리"] > 0, T["단독불량"] / T["단독처리"] * 100, np.nan)
    T["_k"] = pd.to_numeric(T["탱크"], errors="coerce")
    return T.sort_values(["불량률%", "_k"], ascending=[False, True]).drop(columns="_k").reset_index(drop=True)


def gather_extra(money=False):
    """보고서에 더 필요한 자료를 analysis 에서 모은다(하나가 실패해도 나머지는 그대로)."""
    from . import analysis as A
    X = {}

    def put(key, fn):
        try:
            v = fn()
            X[key] = v[0] if isinstance(v, tuple) else v
        except Exception as e:      # 자료가 없으면 그 절만 '자료 없음'
            X.setdefault("_err", {})[key] = repr(e)[:200]
    put("scr", lambda: A.defect_rows("균긁기"))
    put("kwj", lambda: A.defect_rows("권지"))
    put("ssp", A.paengi_in_ss_rooms)
    put("switch", A.crop_switches)
    put("nodata", A.stocked_no_data)
    put("rep", A.repairs)
    put("cultenv", A.cult_env_monthly)
    if money:
        put("sales", A.sales_monthly)

        def _fax():
            from . import etl_fax
            return etl_fax.daily()
        put("faxd", _fax)
    return X


def diagnose(month, pm, sm, cm, cost, K, B, an, env, tank, cycles=None, tanks=None, stock=None, extra=None, money=False, today=None):
    X = extra or {}
    R = C.RULES
    today = pd.Timestamp(today or pd.Timestamp.today()).normalize()
    prev, py = prev_month(month), prev_month(month, 12)
    last12 = [prev_month(month, i) for i in range(12, 0, -1)]          # 이달을 뺀 직전 12개월
    m_end = pd.Timestamp(month + "-01") + pd.offsets.MonthEnd(0)
    partial = month == today.strftime("%Y-%m")
    D = {"month": month, "prev": prev, "py": py, "partial": partial, "asof": today, "money": money, "score": [], "find": [], "act": [], "sec": {}}
    sec = D["sec"]
    mlabel, plabel = f"{int(month[5:])}월", f"{int(prev[5:])}월"

    def find(kind, area, text, w=1.0, mny=False):
        if mny and not money:
            return
        D["find"].append({"kind": kind, "area": area, "text": text, "w": w, "money": mny})

    def act(task, why, who, when, w=1.0, mny=False):
        if mny and not money:
            return
        D["act"].append({"과제": task, "근거": why, "담당": who, "기한": when, "w": w, "money": mny})

    def hist(df, col, key="월"):
        if df is None or len(df) == 0 or col not in df:
            return []
        return [num(v) for v in df[df[key].astype(str).isin(last12)][col].tolist()]

    def score(name, cur, prv, yoy, h, better, unit="", nd=1, thr=None, status=None, mny=False, note=""):
        if mny and not money:
            return NA
        if num(cur) is None and (mny or num(prv) is None):
            return NA
        st = status or judge(cur, h, better, thr)
        if status is None and thr is None and better == "hi" and st in (GOOD, INFO) and num(cur) is not None and num(yoy):
            if num(cur) < num(yoy) * 0.95:                      # 계절 품목이라 전년 같은 달보다 5% 넘게 낮으면 주의
                st = WARN; note = (note + " " if note else "") + f"전년 대비 {(num(cur)/num(yoy)-1)*100:+.0f}%"
        hh = [x for x in h if x is not None]
        D["score"].append({"지표": name, "cur": num(cur), "prev": num(prv), "yoy": num(yoy), "avg": float(np.mean(hh)) if hh else None,
                           "unit": unit, "nd": nd, "thr": thr, "better": better, "판정": st, "money": mny, "note": note})
        return st

    def safe(fn):
        try:
            fn()
        except Exception as e:
            D.setdefault("_err", []).append(f"{fn.__name__}: {e!r}"[:200])

    cmv = {}
    if cm is not None and len(cm):
        for mm in (month, prev, py):
            x = cm[cm["m"].astype(str) == mm]
            cmv[mm] = dict(zip(x["항목"], x["비율%"]))
    cmh = lambda item: [num(v) for v in cm[(cm["항목"] == item) & (cm["m"].astype(str).isin(last12))]["비율%"].tolist()] if cm is not None and len(cm) else []

    # ───────── 팽이 생산·수율
    def s_paengi():
        r, p, y = _row(pm, month), _row(pm, prev), _row(pm, py)
        if not r:
            return
        dav = lambda x: (num(x.get("생산kg")) / num(x.get("생산일"))) if num(x.get("생산kg")) is not None and num(x.get("생산일")) else None
        pmd = pm.assign(_d=pm["생산kg"] / pm["생산일"].replace(0, np.nan)) if pm is not None and len(pm) else pm
        st_v = score("팽이 일평균 생산량", dav(r), dav(p), dav(y), hist(pmd, "_d"), "hi", " kg", 0)
        st_w = score("팽이 병당중량", r.get("병당중량"), p.get("병당중량"), y.get("병당중량"), hist(pm, "병당중량"), "hi", " g", 1)
        qcol = "QC(서식B)" if num(r.get("QC(서식B)")) is not None else "QC(서식A)"
        st_q = score("팽이 QC 평균", r.get(qcol), p.get(qcol), y.get(qcol), hist(pm, qcol), "hi", " 점", 1)
        kg, kgp, n, np_ = num(r.get("생산kg")), num(p.get("생산kg")), num(r.get("입상병수")), num(p.get("입상병수"))
        dec = None
        if None not in (kg, kgp, n, np_) and n > 0 and np_ > 0 and not partial:
            w0, w1 = kgp / np_ * 1000, kg / n * 1000
            dec = {"prev": kgp, "cur": kg, "vol": (n - np_) * w0 / 1000, "yld": n * (w1 - w0) / 1000, "w0": w0, "w1": w1, "n0": np_, "n1": n,
                   "d0": num(p.get("생산일")), "d1": num(r.get("생산일"))}
            dk = kg - kgp
            if abs(dk) / kgp >= 0.03:
                find("bad" if dk < 0 else "good", "팽이 생산",
                     f"팽이 생산량 {kg/1000:,.1f}톤 — 전월 {kgp/1000:,.1f}톤보다 {dk/1000:+,.1f}톤({dk/kgp*100:+.1f}%). "
                     f"이 가운데 {dec['vol']/1000:+,.1f}톤은 수확 병수 변화(생산일 {fmt(dec['d0'],0)}→{fmt(dec['d1'],0)}일), "
                     f"{dec['yld']/1000:+,.1f}톤은 병당 수확량 변화({w1-w0:+.1f}g, 생산량÷입상 병수 기준)에서 나옴.", 1.2 if dk < 0 else 0.8)
        w, wp, wy = num(r.get("병당중량")), num(p.get("병당중량")), num(y.get("병당중량"))
        if w is not None and wp is not None and abs(w - wp) >= 4:
            yy = f", 전년 같은 달 {wy:.1f}g 대비 {w-wy:+.1f}g" if wy is not None else ""
            find("bad" if (w < wp and st_w in (WARN, BAD)) else "risk" if w < wp else "good", "팽이 수율",
                 f"팽이 병당중량 {w:.1f}g — 전월 대비 {w-wp:+.1f}g{yy}.", 1.0)
        q, qp = num(r.get(qcol)), num(p.get(qcol))
        q2 = num(_row(pm, prev_month(month, 2)).get(qcol))
        if q is not None and qp is not None and q < qp - 1:
            trend = " 두 달 연속 하락." if q2 is not None and qp < q2 else ""
            find("risk", "팽이 품질", f"팽이 QC 평균 {q:.1f}점 — 전월 {qp:.1f}점에서 {q-qp:+.1f}점.{trend} 갓·대 균일도 항목을 방별로 확인할 필요.", 0.9)
            act("QC 점수가 낮은 생육실의 갓·대 항목 원인 확인", f"QC {qp:.1f}→{q:.1f}점" + (" (두 달 연속 하락)" if trend else ""), W_OPS, "2주 안", 0.8)
        sec["p"] = {"dec": dec, "qcol": qcol}
        # 방별 편차
        if K is not None and len(K) and "수확시작" in K:
            km = K[K["완결"] & (_ms(K["수확시작"]) == month)].copy()
            if len(km) >= 4:
                g = km.groupby("생육실").agg(배치=("bid", "size"), 병당중량=("병당중량_표시", "mean"), QC=("QC", "mean"), 총일수=("총일수", "mean"),
                                           긁기불량=("긁기불량률%", "mean"), 권지불량=("권지불량률%", "mean")).reset_index()
                mu, sd = km["병당중량_표시"].mean(), km["병당중량_표시"].std()
                cut = mu - max(6.0, 0.5 * (sd if pd.notna(sd) else 0))
                low = g[g["병당중량"] <= cut].sort_values("병당중량")
                qmu = km["QC"].mean()
                lowq = g[g["QC"] <= qmu - 4].sort_values("QC")
                sec["p"].update({"km": km, "rooms": g, "mu": mu, "cut": cut, "qmu": qmu})
                if len(low):
                    names = "·".join(f"{int(v)}번({w_:.0f}g)" for v, w_ in zip(low["생육실"], low["병당중량"]))
                    find("risk", "팽이 수율", f"생육실 {names}의 이달 수확 배치 병당중량이 전체 평균 {mu:.0f}g보다 6g 넘게 낮음 — 방별 편차 {g['병당중량'].max()-g['병당중량'].min():.0f}g.", 0.9)
                    act(f"병당중량 하위 생육실({'·'.join(str(int(v)) for v in low['생육실'])}번)의 냉방·환기·가습 설정과 실측값 비교", f"평균 {mu:.0f}g 대비 −{mu-low['병당중량'].min():.0f}g까지", W_OPS, "2주 안", 0.8)
                if len(lowq):
                    find("risk", "팽이 품질", "QC가 평균보다 4점 넘게 낮은 방: " + "·".join(f"생육실 {int(v)}({q_:.1f}점)" for v, q_ in zip(lowq["생육실"], lowq["QC"])) + ".", 0.6)
    safe(s_paengi)

    # ───────── 팽이 균긁기 (배양 단계 오염)
    def s_scrape():
        thr = R.get("scrape_bad_paengi", 0.8)
        v, vp, vy = cmv.get(month, {}).get("균긁기불량(팽이)"), cmv.get(prev, {}).get("균긁기불량(팽이)"), cmv.get(py, {}).get("균긁기불량(팽이)")
        S = X.get("scr")
        if S is not None and len(S):
            S = S[_ms(S["날짜"]) == month].copy()
            for c in ("처리", "불량"):
                S[c] = pd.to_numeric(S[c], errors="coerce").fillna(0)
        if (num(v) is None) and S is not None and len(S) and S["처리"].sum() > 0:
            v = S["불량"].sum() / S["처리"].sum() * 100
        st = score("팽이 균긁기 불량률", v, vp, vy, cmh("균긁기불량(팽이)"), "lo", "%", 2, thr=thr)
        if S is None or not len(S):
            return
        day = S.groupby("날짜").agg(처리=("처리", "sum"), 불량=("불량", "sum")).reset_index()
        day["불량률%"] = np.where(day["처리"] > 0, day["불량"] / day["처리"] * 100, np.nan)
        hi_cut = thr * R.get("scrape_high_mult", 2.5)
        hi = S[S["불량률%"] >= hi_cut].sort_values("불량률%", ascending=False)
        tot = S["불량"].sum()
        top3 = S.sort_values("불량", ascending=False).head(3)
        share = top3["불량"].sum() / tot * 100 if tot > 0 else np.nan
        T = tank_table(S)
        sec["scr"] = {"rows": S, "day": day, "thr": thr, "hi": hi, "hi_cut": hi_cut, "tanks": T, "share3": share, "rate": num(v)}
        over = int((day["불량률%"] > thr).sum())
        vv = num(v)
        if vv is not None:
            base = f"팽이 균긁기 불량률 {vv:.2f}% (기준 {thr}%" + (f", 전월 {num(vp):.2f}%" if num(vp) is not None else "") + f") — 작업 {len(day)}일 중 {over}일이 기준 초과."
            if st in (WARN, BAD):
                find("bad", "배양 오염", base + (f" 불량 {tot:,.0f}병의 {share:.0f}%가 상위 3회에 집중." if pd.notna(share) else ""), 1.3)
            elif over == 0:
                find("good", "배양 오염", base.replace(" — ", " — 기준 이내, "), 0.7)
            else:
                find("risk", "배양 오염", f"균긁기 불량률은 월 평균으로는 기준 이내지만 작업 {len(day)}일 중 {over}일이 기준({thr}%)을 넘어 날짜별 편차가 큼.", 0.8)
        if len(hi):
            lst = ", ".join(f"{md(r['날짜'])} {r['방']}({r['불량률%']:.1f}%, 접종 {md(r['접종일'])}" + (f", 탱크 {r['탱크']}" if str(r.get('탱크') or '') not in ('', 'None', 'nan') else "") + ")" for _, r in hi.head(4).iterrows())
            find("bad" if len(hi) >= 2 else "risk", "배양 오염", f"불량률이 기준의 {R.get('scrape_high_mult', 2.5)}배({hi_cut:.1f}%)를 넘은 작업 {len(hi)}회: {lst}.", 1.1)
            act("균긁기 불량이 높았던 접종일의 살균·접종·배양실 기록 대조(같은 날 다른 방과 비교)", f"{len(hi)}회, 최고 {hi['불량률%'].max():.1f}%", W_CULT, "1주 안", 1.1)
        if len(T):
            bad_t = T[(T["불량률%"] > thr) & (T["일수"] >= 2)]
            if len(bad_t):
                names = ", ".join(f"{r['탱크']}번({r['불량률%']:.2f}%, {int(r['일수'])}일)" for _, r in bad_t.head(4).iterrows())
                find("risk", "종균·액탱크", f"참여한 날 기준 불량률이 기준을 넘은 탱크: {names}. 두 탱크를 섞어 쓴 날이 많아 탱크 하나의 문제로 단정할 수는 없음.", 0.9)
                act(f"탱크 {'·'.join(bad_t['탱크'].head(4))}번 라인·밸브 세척 상태와 해당 종균 계통 확인", "탱크별 불량률(참여 기준) 기준 초과", W_CULT, "1주 안", 0.9)
    safe(s_scrape)

    # ───────── 팽이 권지 LOSS
    def s_kwonji():
        thr = R.get("kwonji_bad", 1.0)
        sthr = R.get("scrape_bad_paengi", 0.8) * R.get("scrape_high_mult", 2.5)
        v, vp, vy = cmv.get(month, {}).get("권지불량(팽이)"), cmv.get(prev, {}).get("권지불량(팽이)"), cmv.get(py, {}).get("권지불량(팽이)")
        Q = X.get("kwj")
        if Q is not None and len(Q):
            Q = Q[_ms(Q["날짜"]) == month].copy()
            for c in ("처리", "불량"):
                Q[c] = pd.to_numeric(Q[c], errors="coerce").fillna(0)
        if (num(v) is None) and Q is not None and len(Q) and Q["처리"].sum() > 0:
            v = Q["불량"].sum() / Q["처리"].sum() * 100
        st = score("팽이 권지 LOSS율", v, vp, vy, cmh("권지불량(팽이)"), "lo", "%", 2, thr=thr)
        if Q is None or not len(Q):
            return
        tot, proc = Q["불량"].sum(), Q["처리"].sum()
        g = Q.groupby("방").agg(횟수=("처리", "size"), 처리=("처리", "sum"), 불량=("불량", "sum")).reset_index()
        g["LOSS율%"] = np.where(g["처리"] > 0, g["불량"] / g["처리"] * 100, np.nan)
        g = g.sort_values("불량", ascending=False).reset_index(drop=True)
        carry = Q[(pd.to_numeric(Q.get("긁기불량률%"), errors="coerce") >= sthr) & (Q["불량률%"] > thr)] if "긁기불량률%" in Q else Q.iloc[0:0]
        rest = Q.drop(carry.index)
        base = rest["불량"].sum() / rest["처리"].sum() * 100 if rest["처리"].sum() > 0 else np.nan
        top2 = Q.sort_values("불량", ascending=False).head(2)
        share2 = top2["불량"].sum() / tot * 100 if tot > 0 else np.nan
        xy = Q[["긁기불량률%", "불량률%"]].apply(pd.to_numeric, errors="coerce").dropna() if "긁기불량률%" in Q else pd.DataFrame()
        corr = float(xy.corr().iloc[0, 1]) if len(xy) >= 6 and xy["긁기불량률%"].std() > 0 and xy["불량률%"].std() > 0 else None
        sec["kwj"] = {"rows": Q, "rooms": g, "thr": thr, "carry": carry, "base": base, "share2": share2, "corr": corr, "sthr": sthr, "rate": num(v)}
        vv = num(v)
        if vv is None:
            return
        head = f"팽이 권지 LOSS율 {vv:.2f}% (기준 {thr}%" + (f", 전월 {num(vp):.2f}%" if num(vp) is not None else "") + ")"
        if st in (WARN, BAD):
            t = head + f" — LOSS {tot:,.0f}병."
            if pd.notna(share2) and share2 >= 30:
                t += " 이 중 " + "·".join(f"{md(r['날짜'])} {r['방']}({r['불량']:,.0f}병, {r['불량률%']:.1f}%)" for _, r in top2.iterrows()) + f" 두 번이 {share2:.0f}%."
            if len(carry):
                t += f" 균긁기 불량률이 {sthr:.1f}% 넘던 배치 {len(carry)}개가 권지에서도 높아(LOSS {carry['불량'].sum():,.0f}병) 배양 단계 오염이 권지까지 이어진 것으로 보임."
                if pd.notna(base):
                    t += f" 이 배치를 빼면 {base:.2f}%."
            find("bad", "권지 LOSS", t, 1.5 if st == BAD else 1.2)
            if len(carry):
                c0 = carry.sort_values("불량", ascending=False)
                act("배양 단계부터 오염됐던 배치의 접종일 기록(살균 사이클·접종실·배양실 위치) 정리와 재발 방지안",
                    "균긁기 " + "·".join(md(d) for d in c0["균긁기일"].head(3)) + f"분, 권지 LOSS {carry['불량'].sum():,.0f}병", W_CULT, "1주 안", 1.5)
        else:
            find("good", "권지 LOSS", head + " — 기준 이내.", 0.6)
        r2 = rest.groupby("방").agg(횟수=("처리", "size"), 처리=("처리", "sum"), 불량=("불량", "sum")).reset_index()
        r2["r"] = np.where(r2["처리"] > 0, r2["불량"] / r2["처리"] * 100, np.nan)
        r2 = r2[(r2["r"] > thr * 1.5) & (r2["불량"] >= 200)].sort_values("r", ascending=False)
        if len(r2):
            find("risk", "권지 LOSS", ("오염 배치와 별개로 " if len(carry) else "") + "LOSS율이 높은 방: " + ", ".join(f"{r['방']}({r['r']:.1f}%, {int(r['횟수'])}회)" for _, r in r2.head(5).iterrows()) + " — 발이 상태·권지 시점·권지 작업 손상 여부 확인 필요.", 1.0)
            act(f"권지 LOSS가 높은 방({', '.join(r2['방'].head(4))})의 발이실 환경 기록과 권지 작업 방식 점검", f"LOSS율 최고 {r2['r'].max():.1f}% (기준 {thr}%)", W_OPS, "2주 안", 1.0)
    safe(s_kwonji)

    # ───────── 접종 손실
    def s_inoc():
        thr = R.get("inoc_loss", 0.2)
        for crop in C.CROPS:
            k = f"접종손실({crop})"
            v = cmv.get(month, {}).get(k)
            if num(v) is None:
                continue
            st = score(f"{crop} 접종 손실률", v, cmv.get(prev, {}).get(k), cmv.get(py, {}).get(k), cmh(k), "lo", "%", 2, thr=thr)
            if st in (WARN, BAD):
                find("risk", "접종", f"{crop} 접종 손실률 {num(v):.2f}% (기준 {thr}%).", 0.6)
    safe(s_inoc)

    # ───────── 새송이 · 팽이 전환
    def s_ss():
        r, p, y = _row(sm, month), _row(sm, prev), _row(sm, py)
        sw = X.get("switch") or {}
        sw_m = {k: pd.Timestamp(v) for k, v in sw.items() if pd.notna(v) and pd.Timestamp(v) <= m_end}
        sw_new = [k for k, v in sw_m.items() if v.strftime("%Y-%m") == month]
        switching = bool(sw_m)
        last_stock = getattr(C, "SS_LAST_STOCK", None)
        sec["ss"] = {"switch": sw_m, "new": sw_new, "last_stock": last_stock}
        if r and C.SHOW_SS:
            kg, kgp = num(r.get("생산kg")), num(p.get("생산kg"))
            score("새송이 생산량", kg, kgp, y.get("생산kg"), hist(sm, "생산kg"), "hi", " kg", 0, status=INFO if switching else None, note="팽이 전환 중" if switching else "")
            if kg:
                st_y = score("새송이 병당 수율", r.get("병당g"), p.get("병당g"), y.get("병당g"), hist(sm, "병당g"), "hi", " g", 0)
                score("새송이 미니 비중", r.get("미니%"), p.get("미니%"), y.get("미니%"), hist(sm, "미니%"), "lo", "%", 1)
                score("새송이 파지 비중", r.get("파지%"), p.get("파지%"), y.get("파지%"), hist(sm, "파지%"), "lo", "%", 1)
                g, gp = num(r.get("병당g")), num(p.get("병당g"))
                if g is not None and gp is not None and g < gp - 10:
                    ex = []
                    for c, nm in (("파지%", "파지"), ("깎기%", "깎기"), ("미니%", "미니")):
                        a, b = num(r.get(c)), num(p.get(c))
                        if a is not None and b is not None:
                            ex.append(f"{nm} {a:.1f}%({a-b:+.1f}p)")
                    find("bad" if st_y in (WARN, BAD) else "risk", "새송이", f"새송이 병당 수율 {g:.0f}g — 전월 {gp:.0f}g보다 {g-gp:+.0f}g. " + ", ".join(ex) + ".", 0.9)
        v = cmv.get(month, {}).get("균긁기불량(새송이)")
        if num(v) is not None and C.SHOW_SS:
            score("새송이 균긁기 불량률", v, cmv.get(prev, {}).get("균긁기불량(새송이)"), cmv.get(py, {}).get("균긁기불량(새송이)"), cmh("균긁기불량(새송이)"), "lo", "%", 2, thr=R.get("scrape_bad_ss", 0.4))
        if switching:
            first = min(sw_m.values())
            kg, kgp = num(r.get("생산kg")) if r else None, num(p.get("생산kg")) if p else None
            t = f"새송이 재배사 {len(sw_m)}개 방이 팽이로 전환됨({md(first)}부터" + (f", 이달 {len(sw_new)}개" if sw_new else "") + ")."
            if not C.SHOW_SS:
                t = f"제2농장(연우 재배사) {len(sw_m)}개 방에서 팽이 재배({md(first)}부터" + (f", 이달 새로 {len(sw_new)}개" if sw_new else "") + ")."
            if last_stock and C.SHOW_SS:
                t += f" 새송이 마지막 입상은 {md(last_stock)}."
            if kg is not None and kgp and C.SHOW_SS:
                t += f" 새송이 생산 {kg/1000:,.1f}톤(전월 {kgp/1000:,.1f}톤, {(kg-kgp)/kgp*100:+.0f}%)." if kg > 0 else f" 이달 새송이 생산 없음(전월 {kgp/1000:,.1f}톤)."
            find("risk", "작물 전환", t + " 전환 방은 방 크기·제어 조건이 본 생육실과 달라 초기 몇 주기는 방별 성적을 따로 봐야 함.", 1.0)
        P = X.get("ssp")
        if P is not None and len(P):
            P = P[pd.to_datetime(P["입상일"], errors="coerce") <= m_end].copy()
            Pm = P[_ms(P["입상일"]) == month]
            sec["ss"]["rooms"] = P
            if len(Pm):
                thr = R.get("scrape_bad_paengi", 0.8)
                tb, tn = pd.to_numeric(Pm["긁기불량"], errors="coerce").sum(), pd.to_numeric(Pm["병수"], errors="coerce").sum()
                rate = tb / (tn + tb) * 100 if tn > 0 else np.nan
                bad = Pm[pd.to_numeric(Pm["불량률%"], errors="coerce") > thr * 2]
                t = f"전환 방 팽이 입상 {len(Pm)}회·{tn:,.0f}병, 균긁기 불량률 {rate:.2f}%."
                if len(bad):
                    t += " 높았던 방: " + ", ".join(f"{r['방']}({md(r['입상일'])}, {num(r['불량률%']):.2f}%)" for _, r in bad.sort_values("불량률%", ascending=False).head(4).iterrows()) + "."
                find("risk" if len(bad) else "good", "작물 전환", t, 0.8)
        N = X.get("nodata")
        if N is not None and len(N) and (partial or prev_month(today.strftime("%Y-%m")) == month):
            rooms = ", ".join(N["방"].astype(str).tolist()[:8])
            last = md(pd.to_datetime(N["마지막기록"]).max())
            find("bad", "환경 기록", f"작성일({md(today)}) 기준 팽이를 입상했는데 유니팜 환경 기록이 없는 방 {len(N)}개: {rooms} (기록 {last}까지). 온도·습도·CO2를 사후에 확인할 방법이 없어 품질 문제의 원인 추적이 불가능함.", 1.4)
            act("전환 재배사 제어기 통신 복구(통신선 극성·국번·수집기 설정 점검)", f"입상 방 {len(N)}개 환경 기록 없음", W_EQ, "즉시", 1.6)
    safe(s_ss)

    # ───────── 살균
    def s_retort():
        if cycles is None or not len(cycles):
            return
        cy = cycles[_ms(cycles["start"]) == month].copy()
        cyp = cycles[_ms(cycles["start"]) == prev]
        if not len(cy):
            return
        cy["구분"] = cy.get("구분", "배지")
        flag_of = lambda d: d[(d.get("구분", "배지") == "이상") | (d["중단횟수"] > 0) | ((d.get("구분", "배지") == "배지") & (d["2차유지분"] < 55)) | (d["최고온도"] < 116)]
        fl, flp = flag_of(cy), (flag_of(cyp) if len(cyp) else cyp)
        ratio = len(fl) / len(cy) * 100
        score("살균 확인 필요 사이클", len(fl), len(flp) if len(cyp) else None, None, [], "lo", " 건", 0,
              status=GOOD if ratio <= 2 else WARN if ratio <= 5 else BAD, note=f"전체 {len(cy)}회 중")
        bj = cy[cy["구분"] == "배지"].sort_values("start")
        grp = bj.groupby("unit")["F0"].agg(횟수="size", 평균="mean", 표준편차="std", 최소="min", 최대="max").reset_index()
        shifts = []
        for u, gdf in bj.groupby("unit"):
            if len(gdf) < 10:
                continue
            a, b = gdf["F0"].iloc[:-5], gdf["F0"].iloc[-5:]
            if b.mean() - a.mean() <= -2.0:
                chg = {nm: (gdf[c].iloc[:-5].mean(), gdf[c].iloc[-5:].mean()) for nm, c in (("승온", "승온분"), ("1차 유지", "1차유지분"), ("2차 유지", "2차유지분"), ("냉각", "냉각분")) if c in gdf}
                shifts.append({"unit": u, "before": a.mean(), "after": b.mean(), "from": gdf["start"].iloc[-5], "chg": {k: v for k, v in chg.items() if abs(v[1] - v[0]) >= 5},
                               "tmax": gdf["최고온도"].iloc[-5:].mean(), "tmax0": gdf["최고온도"].iloc[:-5].mean()})
        odd = cy[(cy["구분"] == "이상") & cy["완료"].astype(bool)] if "완료" in cy else cy.iloc[0:0]
        prog = None
        if len(odd) >= 5 and len(odd) / len(cy) >= 0.2:            # 많은 사이클이 한꺼번에 '이상' = 개별 실패가 아니라 프로그램·기록 변화
            ref = cycles[(cycles.get("구분", "배지") == "배지") & (cycles["start"] < odd["start"].min())].sort_values("start").tail(40)
            if len(ref) >= 10:
                prog = {"n": len(odd), "from": odd["start"].min(), "h1": (ref["1차유지분"].mean(), odd["1차유지분"].mean()), "t1": (ref["1차유지온도"].mean(), odd["1차유지온도"].mean()),
                        "h2": (ref["2차유지분"].mean(), odd["2차유지분"].mean()), "tmax": (ref["최고온도"].mean(), odd["최고온도"].mean())}
        sec["ret"] = {"cy": cy, "flag": fl, "grp": grp, "shifts": shifts, "n": len(cy), "nprev": len(cyp), "prog": prog}
        stops = int(cy["중단횟수"].sum())
        if len(fl) == 0:
            find("good", "살균", f"살균 {len(cy)}회 모두 기준 충족(중단 0회, 2차 유지·최고온도 기준 이내).", 0.6)
        elif prog:
            find("bad", "살균", f"{md(prog['from'])}부터 살균 {prog['n']}회(이달 {len(cy)}회 중)가 평소 곡선과 달라 '이상'으로 분류됨 — 1차 유지(105℃ 구간) {prog['h1'][0]:.0f}→{prog['h1'][1]:.0f}분, 1차 유지온도 {prog['t1'][0]:.1f}→{prog['t1'][1]:.1f}℃. "
                 f"2차 유지 {prog['h2'][0]:.0f}→{prog['h2'][1]:.0f}분, 최고온도 {prog['tmax'][0]:.1f}→{prog['tmax'][1]:.1f}℃. 개별 실패가 아니라 살균 프로그램을 바꿨거나 1차 구간 온도가 낮게 잡히는 것으로 보임 — 의도한 변경인지 확인 필요.", 1.25)
            act("살균 1차 유지(105℃) 구간이 짧아진 이유 확인 — 의도한 변경이면 앱 판정 기준을 새 프로그램에 맞춤", f"{md(prog['from'])}부터 {prog['n']}회, 1차 유지 {prog['h1'][0]:.0f}→{prog['h1'][1]:.0f}분", W_RET, "즉시", 1.3)
        else:
            kinds = []
            if (cy["구분"] == "이상").sum():
                kinds.append(f"곡선 이상 {(cy['구분'] == '이상').sum()}회")
            if stops:
                kinds.append(f"중단 {stops}회")
            find("risk", "살균", f"살균 {len(cy)}회 중 확인 필요 {len(fl)}회(" + ", ".join(kinds or ["유지시간·온도 미달"]) + "). 해당 사이클에 들어간 배지의 접종분은 균긁기 때 따로 확인 필요.", 0.9)
        for s in shifts:
            parts = ", ".join(f"{k} {v[0]:.0f}→{v[1]:.0f}분" for k, v in s["chg"].items())
            find("risk", "살균", f"{s['unit']} 배지 살균 F0가 {md(s['from'])}부터 평균 {s['after']:.1f}로, 그전 {s['before']:.1f}보다 {s['after']-s['before']:.1f} 낮아짐."
                 + (f" 구간별로는 {parts}이 달라졌고" if parts else " 구간 시간은 그대로이고") + f" 최고온도는 {s['tmax0']:.1f}→{s['tmax']:.1f}℃."
                 + ("" if parts else " 온도 센서 값이 달라졌을 가능성."), 1.0)
            act(f"살균솥 {s['unit']} F0가 낮아진 원인 확인(" + (parts if parts else "온도 센서 보정") + ")", f"F0 {s['before']:.1f}→{s['after']:.1f} ({md(s['from'])}부터)", W_RET, "1주 안", 1.0)
        if len(shifts) >= 2 and len({pd.Timestamp(s["from"]).normalize() for s in shifts}) <= 2:
            find("risk", "살균", f"솥 {len(shifts)}대의 F0가 같은 시기({md(min(s['from'] for s in shifts))}쯤)에 함께 낮아져 솥 하나의 고장보다 공통 원인(냉각수·보일러 증기 압력, 프로그램 설정 변경, 적재량 변화) 가능성이 큼.", 1.05)
    safe(s_retort)

    # ───────── 종균·액탱크
    def s_tanks():
        if tanks is None or not len(tanks):
            return
        tk = tanks[_ms(tanks["일시"]) == month].copy()
        if not len(tk):
            return
        wd, phl = getattr(C, "TANK_WAIT_WARN_DAYS", 4), getattr(C, "TANK_PH_LOW", 6.15)
        late = tk[pd.to_numeric(tk.get("살균후대기일"), errors="coerce") >= wd] if "살균후대기일" in tk else tk.iloc[0:0]
        lowph = tk[(tk["품종"] == "팽이") & (pd.to_numeric(tk["pH"], errors="coerce") <= phl)]
        sec["tank"] = {"tk": tk, "late": late, "lowph": lowph, "wd": wd, "phl": phl}
        if len(late):
            find("risk", "종균·액탱크", f"배지 살균 뒤 {wd}일 이상 지나 접종한 액탱크 {len(late)}개: " + ", ".join(f"{md(r['일시'])} {r['품종']} {r['탱크NO']}번({num(r['살균후대기일']):.0f}일)" for _, r in late.head(4).iterrows())
                 + ". 이 탱크로 접종한 병의 균긁기 결과를 따로 확인.", 0.8)
            act("살균 후 대기가 길었던 탱크로 접종한 배치의 균긁기 불량률 추적", f"{len(late)}개 탱크, 최장 {pd.to_numeric(late['살균후대기일'], errors='coerce').max():.0f}일", W_CULT, "균긁기 때", 0.7)
        elif len(tk) >= 5:
            find("good", "종균·액탱크", f"액탱크 {len(tk)}개 모두 살균 뒤 {wd}일 안에 접종(평균 {pd.to_numeric(tk['살균후대기일'], errors='coerce').mean():.1f}일).", 0.4)
        if len(lowph):
            find("risk", "종균·액탱크", f"팽이 탱크 pH가 참고 하한 {phl} 이하인 탱크 {len(lowph)}개(최저 {pd.to_numeric(lowph['pH'], errors='coerce').min():.2f}) — 불량률과의 상관은 약하지만 오염 조사 때 함께 볼 항목.", 0.4)
    safe(s_tanks)

    # ───────── 이상 감시 · 환경 기록
    def s_anom():
        if an is None or not len(an):
            return
        am = an[_ms(an["날짜"]) == month]
        AP = X.get("an_prev")
        has_prev = AP is not None
        ap = AP[_ms(AP["날짜"]) == prev] if has_prev and len(AP) else an.iloc[0:0]
        n_hi, n_mid = int((am["심각도"] == "높음").sum()), int((am["심각도"] == "중간").sum())
        p_hm = int(ap["심각도"].isin(["높음", "중간"]).sum()) if has_prev else None
        score("이상 감시 항목(높음·중간)", n_hi + n_mid, p_hm, None, [], "lo", " 건", 0, status=GOOD if n_hi == 0 and n_mid <= 5 else WARN if n_hi <= 5 else BAD, note=f"높음 {n_hi}건")
        cnt = am.groupby(["심각도", "분류"]).size().reset_index(name="이달")
        if has_prev:
            cnt = cnt.merge(ap.groupby(["심각도", "분류"]).size().reset_index(name="전월"), on=["심각도", "분류"], how="outer").fillna(0)
            cnt[["이달", "전월"]] = cnt[["이달", "전월"]].astype(int)
        order = {"높음": 0, "중간": 1, "낮음": 2}
        cnt = cnt.sort_values(["심각도", "이달"], key=lambda s: s.map(order) if s.name == "심각도" else -s).reset_index(drop=True)
        rooms = am[am["심각도"].isin(["높음", "중간"])].groupby("방").size().sort_values(ascending=False)
        sec["an"] = {"am": am, "cnt": cnt, "rooms": rooms, "has_prev": has_prev}
        lg = am[am["분류"] == "로그 중단"]
        if len(lg):
            rs = sorted(set(lg["방"].astype(str)))
            N_ = X.get("nodata")
            used = set(N_["방"].astype(str)) & set(rs) if N_ is not None and len(N_) else set()
            find("bad" if used else "risk", "환경 기록", f"유니팜 환경 기록이 끊긴 방 {len(rs)}개({', '.join(rs[:10])}{' 등' if len(rs) > 10 else ''}, 첫 발생 {md(lg['날짜'].min())}). "
                 + ("기록이 없는 기간은 설정 이탈·설비 고장을 사후에 확인할 수 없음." if used else "재배 중인 방이면 복구가 필요하고, 쓰지 않는 방이면 감시 대상에서 빼면 됨."), 1.2 if used else 0.7)
            act("유니팜 기록이 끊긴 방의 제어기·통신 복구(쓰지 않는 방은 감시 제외)", f"로그 중단 {len(rs)}개 방", W_EQ, "즉시" if used else "2주 안", 1.4 if used else 0.6)
        er = am[am["분류"] == "장비 에러"]
        if len(er):
            find("risk", "설비 이상", f"장비 에러 {len(er)}건(" + ", ".join(sorted(set(er["방"].astype(str)))[:6]) + ") — 에러가 2시간 넘게 이어진 날 기준.", 0.7)
            act("장비 에러가 난 방(" + ", ".join(sorted(set(er["방"].astype(str)))[:4]) + ") 제어반 에러 이력 확인", f"{len(er)}건", W_EQ, "2주 안", 0.6)
        tr = am[am["분류"] == "온도 추종오차"]
        if len(tr):
            find("risk", "설비 이상", f"설정 온도를 {R.get('track_err_c', 2.0)}℃ 넘게 못 따라간 방 {tr['방'].nunique()}개(" + ", ".join(sorted(set(tr["방"].astype(str)))[:6]) + ") — 냉동기 능력·냉매·도어 기밀 점검 대상.", 0.8)
            act("온도 추종오차가 난 방의 냉동기·냉매·도어 패킹 점검", f"{tr['방'].nunique()}개 방", W_EQ, "2주 안", 0.8)
        sp = am[am["분류"] == "억제 스케줄 늦음"]
        if len(sp):
            find("risk", "팽이 재배", f"억제(저온) 단계 설정 전환이 표준보다 늦은 배치 {len(sp)}건 — 대 길이·갓 벌어짐에 영향.", 0.6)
        it = am[am["분류"] == "접종 배지온도"]
        if len(it):
            find("risk", "접종", f"접종 시점 배지 온도가 기준({R.get('inoc_temp_low', 13)}~{R.get('inoc_temp_high', 16)}℃)을 벗어난 날 {len(it)}일 — 냉각실 설정·냉각 시간 확인.", 0.7)
            act("접종 전 배지 온도 기록을 날마다 남기고 기준 이탈 시 접종 시각 조정", f"기준 이탈 {len(it)}일", W_CULT, "다음 달", 0.6)
    safe(s_anom)

    # ───────── 수리 이력
    def s_repair():
        RP = X.get("rep")
        if RP is None or not len(RP):
            return
        rm, rp = RP[_ms(RP["date"]) == month], RP[_ms(RP["date"]) == prev]
        by_area = rm.groupby("구역").size().sort_values(ascending=False)
        by_kind = rm.groupby("분류").size().sort_values(ascending=False)
        rep = rm[~rm["장소"].astype(str).str.startswith("기타")].groupby("장소").size()
        rep = rep[rep >= 2].sort_values(ascending=False)
        sec["rep"] = {"rm": rm, "area": by_area, "kind": by_kind, "repeat": rep, "nprev": len(rp)}
        score("설비 수리·조치", len(rm), len(rp), None, [], "lo", " 건", 0, status=INFO)
        if len(rep):
            find("risk", "설비 수리", f"같은 설비를 이달 두 번 넘게 손본 곳: " + ", ".join(f"{k}({v}회)" for k, v in rep.head(5).items()) + " — 임시 조치로 끝났는지 확인하고 부품 교체·예방 정비로 넘길 대상.", 0.8)
            act("반복 수리 설비(" + ", ".join(rep.index[:3]) + ")의 근본 원인 정리와 예방 정비 일정", f"{len(rep)}곳 반복", W_EQ, "다음 달", 0.8)
    safe(s_repair)

    # ───────── 배양실 환경
    def s_cult():
        CE = X.get("cultenv")
        if CE is None or not len(CE):
            return
        ce = CE[CE["m"].astype(str) == month]
        sec["cult"] = ce
        lim = R.get("cult_temp_c", 2.0)
        bad = ce[(ce["track_err"].abs() >= lim) & ce["room"].astype(str).str.contains("배양")]
        if len(bad):
            find("risk", "배양실", "배양실 온도가 설정과 " + f"{lim}℃ 넘게 차이: " + ", ".join(f"{r['room']}(설정 {r['sp_temp']:.0f}℃, 평균 {r['temp']:.1f}℃)" for _, r in bad.iterrows()) + ".", 0.7)
    safe(s_cult)

    # ───────── 수익성 (경영용)
    def s_money():
        if not money:
            return
        S = X.get("sales")
        M = {}
        if S is not None and len(S):
            for crop in C.CROPS:
                sc = S[S["작물"] == crop]
                r, p, y = _row(sc, month), _row(sc, prev), _row(sc, py)
                M[crop] = {"r": r, "p": p, "y": y, "tb": sc[sc["월"].astype(str).isin(last12 + [month])]}
                if not r:
                    continue
                sch = lambda col: [num(v) for v in sc[sc["월"].astype(str).isin(last12)][col].tolist()]
                score(f"{crop} 박스 단가", r.get("단가박스"), p.get("단가박스"), y.get("단가박스"), sch("단가박스"), "hi", " 원", 0, mny=True)
                if crop == "팽이":
                    score("팽이 병당 마진(매출−원가)", r.get("병당마진"), p.get("병당마진"), y.get("병당마진"), sch("병당마진"), "hi", " 원", 0, mny=True)
                pr, pp = num(r.get("단가박스")), num(p.get("단가박스"))
                rev, revp, kg, kgp, pk, pkp = (num(r.get("매출원")), num(p.get("매출원")), num(r.get("출고kg")), num(p.get("출고kg")), num(r.get("단가kg")), num(p.get("단가kg")))
                if None not in (rev, revp, kg, kgp, pk, pkp) and revp > 0:
                    vol, prc = (kg - kgp) * pkp, kg * (pk - pkp)
                    M[crop]["dec"] = {"prev": revp, "cur": rev, "vol": vol, "prc": prc}
                    if abs(rev - revp) / revp >= 0.03:
                        find("bad" if rev < revp else "good", "수익성", f"{crop} 매출 {rev/1e8:.2f}억 원 — 전월 {revp/1e8:.2f}억 원 대비 {(rev-revp)/1e8:+.2f}억({(rev-revp)/revp*100:+.0f}%). 물량 효과 {vol/1e8:+.2f}억, 단가 효과 {prc/1e8:+.2f}억.", 1.3 if rev < revp else 0.8, mny=True)
                if pr is not None and pp is not None and pp > 0 and abs(pr - pp) / pp >= 0.03:
                    p2 = num(_row(sc, prev_month(month, 2)).get("단가박스"))
                    tr = f" {int(prev_month(month, 2)[5:])}월 {p2:,.0f}원에서 두 달 연속 하락." if p2 is not None and pr < pp < p2 else ""
                    find("bad" if pr < pp else "good", "수익성", f"{crop} 평균 박스 단가 {pr:,.0f}원 — 전월 {pp:,.0f}원 대비 {pr-pp:+,.0f}원({(pr-pp)/pp*100:+.0f}%).{tr}", 1.2 if pr < pp else 0.7, mny=True)
                mg, mgp = num(r.get("병당마진")), num(p.get("병당마진"))
                if crop == "팽이" and num(r.get("병당매출")) is not None:
                    if mg is not None:
                        find("bad" if mg < 100 else "risk" if (mgp is not None and mg < mgp) else "good", "수익성", f"팽이 병당 매출 {num(r.get('병당매출')):,.0f}원, 병당 원가(재료·연료·전기) {num(r.get('병당원가')):,.0f}원 → 차이 {mg:,.0f}원" + (f"(전월 {mgp:,.0f}원)." if mgp is not None else ".") + " 인건비·감가·포장재는 원가에 들어 있지 않음.", 1.2, mny=True)
                    elif mgp is not None:
                        find("risk", "수익성", f"팽이 병당 매출 {num(r.get('병당매출')):,.0f}원. 이달 병당 원가는 연료·전기 자료가 다 들어오지 않아 미확정 — 전월 원가 {num(p.get('병당원가')):,.0f}원을 그대로 쓰면 차이 약 {num(r.get('병당매출'))-num(p.get('병당원가')):,.0f}원(전월 {mgp:,.0f}원).", 1.2, mny=True)
        FX = X.get("faxd")
        if FX is not None and len(FX):
            fx = FX[(FX["작물"] == "팽이")].copy()
            fx["m"] = _ms(fx["날짜"])
            fx["쪽"] = np.where(fx["시장"].astype(str).str.startswith("대전"), "대전 쪽", "서울 쪽")
            def agg(d, keys):
                g_ = d.groupby(keys).agg(박스=("팩스박스", "sum"), 금액=("팩스금액", "sum"), 일수=("날짜", "nunique")).reset_index()
                g_["단가"] = np.where(g_["박스"] > 0, g_["금액"] / g_["박스"], np.nan)
                return g_
            cur, prv = fx[fx["m"] == month], fx[fx["m"] == prev]
            if len(cur):
                mk = agg(cur, ["시장"]).merge(agg(prv, ["시장"])[["시장", "박스", "단가"]].rename(columns={"박스": "전월박스", "단가": "전월단가"}), on="시장", how="left") if len(prv) else agg(cur, ["시장"])
                side = agg(cur, ["쪽"])
                sidep = agg(prv, ["쪽"]) if len(prv) else pd.DataFrame()
                dayp = agg(cur, ["날짜", "쪽"])
                M["fax"] = {"mk": mk.sort_values("박스", ascending=False), "side": side, "sidep": sidep, "day": dayp}
                sd = dict(zip(side["쪽"], side["단가"])); sb = dict(zip(side["쪽"], side["박스"]))
                if "서울 쪽" in sd and "대전 쪽" in sd and pd.notna(sd["서울 쪽"]) and pd.notna(sd["대전 쪽"]):
                    gap = sd["서울 쪽"] - sd["대전 쪽"]
                    shr = sb["대전 쪽"] / (sb["대전 쪽"] + sb["서울 쪽"]) * 100
                    days = sorted(cur["날짜"].unique())[-7:]
                    l7 = agg(cur[cur["날짜"].isin(days)], ["쪽"]); l7d = dict(zip(l7["쪽"], l7["단가"]))
                    gap7 = (l7d.get("서울 쪽", np.nan) - l7d.get("대전 쪽", np.nan))
                    M["fax"].update({"gap": gap, "share": shr, "gap7": gap7, "l7": l7d})
                    t = f"팽이 경락 단가(팩스 판독 기준, 대전 3개 시장과 그 밖 시장): 서울 쪽 {sd['서울 쪽']:,.0f}원, 대전 쪽 {sd['대전 쪽']:,.0f}원 — 차이 {gap:+,.0f}원. 대전 쪽 물량 비중 {shr:.0f}%({sb['대전 쪽']:,.0f}박스)."
                    if pd.notna(gap7) and abs(gap7 - gap) >= 500:
                        t += f" 월말 7일만 보면 서울 쪽 {l7d['서울 쪽']:,.0f}원, 대전 쪽 {l7d['대전 쪽']:,.0f}원(차이 {gap7:+,.0f}원)으로 흐름이 달라짐."
                    gap = gap7 if pd.notna(gap7) else gap
                    if abs(gap) > 500 or abs(sd["서울 쪽"] - sd["대전 쪽"]) > 500:
                        find("risk", "수익성", t, 1.0, mny=True)
                    if gap > 500:
                        act("대전 쪽 출하 물량을 서울 쪽·직거래로 돌릴 수 있는 한도 검토", f"대전 쪽 단가가 {gap:,.0f}원 낮음, 비중 {shr:.0f}%", W_MGT, "다음 달", 1.0, mny=True)
        if cost is not None and len(cost):
            cc = {}
            for crop in C.CROPS:
                c1 = cost[(cost["월"] == month) & (cost["작물"] == crop)]; c0 = cost[(cost["월"] == prev) & (cost["작물"] == crop)]
                cc[crop] = {"r": c1.iloc[0].to_dict() if len(c1) else {}, "p": c0.iloc[0].to_dict() if len(c0) else {}}
            M["cost"] = cc
            r, p = cc["팽이"]["r"], cc["팽이"]["p"]
            hc = [num(v) for v in cost[(cost["작물"] == "팽이") & (cost["월"].isin(last12))]["합계"].tolist()]
            score("팽이 병당 원가", r.get("합계"), p.get("합계"), None, hc, "lo", " 원", 1, mny=True)
            if num(r.get("합계")) is not None and num(p.get("합계")) is not None:
                parts = [(k, (num(r.get(k)) or 0) - (num(p.get(k)) or 0)) for k in ("원재료비", "연료비", "배양전기", "생육전기")]
                big = max(parts, key=lambda t: abs(t[1]))
                d_ = num(r.get("합계")) - num(p.get("합계"))
                if abs(d_) >= 3:
                    find("bad" if d_ > 0 else "good", "수익성", f"팽이 병당 원가 {num(r.get('합계')):.1f}원 — 전월 대비 {d_:+.1f}원. 가장 크게 움직인 항목은 {big[0]}({big[1]:+.1f}원).", 0.9, mny=True)
            elif r and num(r.get("합계")) is None:
                miss = [k for k in ("원재료비", "연료비", "배양전기", "생육전기") if num(r.get(k)) is None]
                M["cost_miss"] = miss
        sec["money"] = M
    safe(s_money)

    # ───────── 잘된 점 보충: 양호 판정이면서 전월보다 나아졌거나 기준 이내인 지표
    n_good = sum(1 for f in D["find"] if f["kind"] == "good")
    for s in D["score"]:
        if n_good >= 4:
            break
        if s["판정"] != GOOD or s["cur"] is None or s["prev"] is None:
            continue
        d_ = s["cur"] - s["prev"]
        improved = (s["better"] == "lo" and s["cur"] <= s["prev"] * 0.85) or (s["better"] == "hi" and s["cur"] >= s["prev"] * 1.02)
        within = s["thr"] is not None and s["cur"] <= s["thr"]
        worse = (s["better"] == "lo" and s["cur"] > s["prev"] * 1.2) or (s["better"] == "hi" and s["cur"] < s["prev"] * 0.98)
        if worse or not (improved or within) or any(f["kind"] == "good" and s["지표"].replace("율", "") in f["text"] for f in D["find"]):
            continue
        t = f"{s['지표']} {fmt(s['cur'], s['nd'], s['unit'])} — 전월 {fmt(s['prev'], s['nd'], s['unit'])}" + ("에서 개선" if improved else f" 대비 {sg(d_, s['nd'])}") + (f", 기준 {s['thr']}{s['unit'].strip()} 이내." if within else ".")
        find("good", "지표", t, 0.5 if improved else 0.3, mny=s["money"]); n_good += 1

    # ───────── 정리
    D["find"].sort(key=lambda f: -f["w"])
    seen, acts = set(), []
    for a in sorted(D["act"], key=lambda a: -a["w"]):
        if a["과제"] in seen:
            continue
        seen.add(a["과제"]); acts.append(a)
    D["act"] = acts
    sc = [s for s in D["score"] if s["판정"] in (GOOD, WARN, BAD)]
    D["count"] = {k: sum(1 for s in sc if s["판정"] == k) for k in (GOOD, WARN, BAD)}
    bad = [f for f in D["find"] if f["kind"] == "bad"]
    D["headline"] = (f"판정 대상 {len(sc)}개 지표 중 경고 {D['count'][BAD]} · 주의 {D['count'][WARN]} · 양호 {D['count'][GOOD]}."
                     + (f" 이달 가장 큰 문제: {bad[0]['area']}." if bad else " 큰 문제 없음."))
    return D
