# -*- coding: utf-8 -*-
"""카톡 아침 알림 — 메인PC에 로그인된 PC카카오톡의 단톡방 창에 글을 써 넣는다.
갱신(refresh_all.bat)이 끝난 뒤 `python -m mushroom_app.kakao` 로 보낸다. --dry-run 이면 화면에만 출력.

설정 파일: DATA_DIR\\kakao_config.json  (앱 데이터 관리 → 카톡 알림 에서 만들 수 있다. 비밀번호·키는 없다)
  {"room": "단톡방 이름(카톡에 보이는 그대로)", "min_level": "참고", "max_items": 8, "site": "https://farm.cod-elnath.ts.net"}

방식: 카카오는 개인 단톡방에 쓰는 API가 없어서, 열려 있는 채팅방 창의 입력칸에 글을 넣고 Enter 를 보낸다(pywin32).
  - 방 창이 안 열려 있으면 카톡 메인 창의 검색칸에 방 이름을 넣어 연다.
  - 창 제목이 방 이름과 같아야 한다. 같은 이름의 방이 둘이면 먼저 찾히는 쪽으로 간다.
  - PC카톡이 잠금(자리 비움 잠금)이면 못 쓴다. 설정 → 잠금 모드를 끄는 게 좋다.
  - 카카오가 권장하는 방식은 아니다. 하루 한두 번 짧은 글 정도로만 쓴다.
"""
import os, sys, json, time
import pandas as pd
from . import config as C, analysis as A, notify

CONFIG = os.path.join(C.DATA_DIR, "kakao_config.json")
LEVEL = notify.LEVEL


def load_config():
    if not os.path.exists(CONFIG):
        return None
    return json.load(open(CONFIG, encoding="utf-8"))


def save_config(cfg):
    C.ensure_dirs()
    json.dump(cfg, open(CONFIG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def cooler_surge(ref_date, env=None, min_up=None, ratio=None, spike=None, tol_day=2, lookback=150, min_ref=4):
    """냉각기 가동률이 '그 방의 같은 사이클 일차 평소'보다 유독 높은 방 (어제 기준).
    팽이 발이실·생육실, 새송이 A~D: 같은 방·같은 일차(±tol_day)의 이전 배치들(최근 lookback일) 중앙값과 견준다 → 억제 단계처럼
    원래 많이 도는 시기는 평소도 같이 높아서 안 걸린다. 냉각실·배양실처럼 사이클이 없는 방은 최근 14일 중앙값과 견준다.
    v1.22.0: 하루만 살짝 높은 날은 빼고, 평소보다 min_up(20%p)·ratio(1.5배) 넘게 높은 날이 이틀 연속이거나
             하루라도 spike(35%p) 넘게 높은 방만 알린다 (8~10월 기준 알림 뜨는 아침 47% → 23%). 기본값은 config.RULES.
    반환 [(방, 어제 가동률, 평소 가동률, 설명)]"""
    R = C.RULES
    min_up = R.get("surge_up", 0.15) if min_up is None else min_up
    ratio = R.get("surge_ratio", 1.5) if ratio is None else ratio
    spike = R.get("surge_spike", 0.35) if spike is None else spike
    env = A.env_daily() if env is None else env
    if env is None or env.empty or "cool" not in env:
        return []
    y = pd.Timestamp(ref_date).normalize()
    y0 = y - pd.Timedelta(days=1)
    out, covered = [], set()
    frames = []
    try:
        K = A.paengi_chain(); frames.append(A.paengi_batch_env(K, env))
    except Exception:
        pass
    try:
        B = A.ss_batches(); frames.append(A.ss_batch_env(B, env))
    except Exception:
        pass
    frames = [f for f in frames if f is not None and len(f) and "cool" in f]
    if frames:
        X = pd.concat(frames, ignore_index=True)
        X = X[~X.room.str.startswith("배양실") & X.cool.notna()]

        def day_hits(d):
            """그날 '평소보다 높은' 방 {방: (가동률, 평소, 일차, 초과분)} 과 그날 비교한 방 목록"""
            today_rows = X[X.date == d].drop_duplicates("room")
            ref = X[(X.date < d - pd.Timedelta(days=3)) & (X.date >= d - pd.Timedelta(days=lookback))]
            rows = []
            for _, r in today_rows.iterrows():
                g = ref[(ref.room == r.room) & ((ref.cday - r.cday).abs() <= tol_day)]
                g = g[g.bid != r.bid] if "bid" in g else g
                if len(g) >= min_ref:
                    m = float(g.cool.median())
                    rows.append({"room": r.room, "farm": ("1433" if str(r.room).startswith(("발이실", "생육실")) else str(r.room)[0]),
                                 "cool": float(r.cool), "med": m, "cday": int(r.cday), "d": float(r.cool) - m})
            if not rows:
                return {}, set(today_rows.room)
            Rr = pd.DataFrame(rows)
            # 더운 날은 재배사(동) 전체가 같이 오른다 → 같은 동의 중앙값 상승분을 뺀 '그 방만의 초과분'으로 본다
            Rr["shift"] = Rr.groupby("farm")["d"].transform("median").clip(lower=0)
            Rr["excess"] = Rr["d"] - Rr["shift"]
            hit = Rr[(Rr["excess"] >= min_up) & (Rr["cool"] >= ratio * Rr["med"].clip(lower=0.02))]
            return {r.room: (r.cool, r.med, r.cday, r.excess) for r in hit.itertuples()}, set(today_rows.room)

        now, covered = day_hits(y)
        prev, _ = day_hits(y0)
        for room, (c, m, cday, ex) in sorted(now.items(), key=lambda kv: -kv[1][3]):
            if room in prev or ex >= spike:
                out.append((room, c, m, f"{cday}일차 평소" + (" · 이틀째" if room in prev else "")))
    # 사이클이 없는 방(냉각실 등): 최근 14일 중앙값
    e = env[~env.room.isin(C.MONITOR_EXCLUDE | C.EXCLUDE_ROOMS) & ~env.room.isin(covered) & env.room.str.startswith("냉각")]

    def flat_hits(d):
        t = e[(e.date == d) & (e.run > 0.5)]
        base = e[(e.date < d) & (e.date >= d - pd.Timedelta(days=14)) & (e.run > 0.5)]
        med = base.groupby("room")["cool"].median(); nb = base.groupby("room").size()
        hits = {}
        for _, r in t.iterrows():
            m = med.get(r.room)
            if pd.notna(r.cool) and pd.notna(m) and nb.get(r.room, 0) >= 7 and m >= 0.03 and r.cool - m >= min_up and r.cool >= ratio * m:
                hits[r.room] = (float(r.cool), float(m))
        return hits

    now_f, prev_f = flat_hits(y), flat_hits(y0)
    for room, (c, m) in now_f.items():
        if room in prev_f or c - m >= spike:
            out.append((room, c, m, "최근 14일 평소" + (" · 이틀째" if room in prev_f else "")))
    out.sort(key=lambda t_: -(t_[1] - t_[2]))
    return out


def forecast_today(ref_date=None):
    """오늘 날씨 예보 한 줄 (Open-Meteo). 실패하면 None."""
    try:
        from . import weather
        lat, lon = C.FARM_LATLON
        js = weather._get(weather.FORECAST, {"latitude": lat, "longitude": lon, "timezone": "Asia/Seoul", "forecast_days": 2,
                                            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,weathercode,wind_speed_10m_max"}, timeout=15)
        d = js["daily"]; i = 0
        if ref_date is not None:
            ds = pd.Timestamp(ref_date).strftime("%Y-%m-%d")
            i = d["time"].index(ds) if ds in d["time"] else 0
        code = int(d["weathercode"][i] or 0)
        sky = "맑음" if code == 0 else "구름 조금" if code in (1, 2) else "흐림" if code == 3 else "안개" if code in (45, 48) else \
              "이슬비" if code in (51, 53, 55) else "비" if code in (61, 63, 65, 80, 81, 82) else "눈" if code in (71, 73, 75, 77, 85, 86) else "뇌우" if code >= 95 else "흐림"
        pr = d["precipitation_sum"][i] or 0; pp = d["precipitation_probability_max"][i]
        return (f"{sky}, {d['temperature_2m_min'][i]:.0f}~{d['temperature_2m_max'][i]:.0f}℃" +
                (f", 비 {pr:.0f}mm(확률 {pp:.0f}%)" if pr >= 1 or (pp is not None and pp >= 50) else "") +
                (f", 바람 {d['wind_speed_10m_max'][i]:.0f}km/h" if (d["wind_speed_10m_max"][i] or 0) >= 30 else ""))
    except Exception:
        return None


def compose(ref_date=None, cfg=None):
    """카톡 글. 관리자가 눈으로 놓치기 쉬운 것만: 0 살균솥 → 1 냉각실 → 2 냉각기 가동률 상승 → 3 센서 이상 → 4 오늘 날씨 → 주소."""
    cfg = cfg or load_config() or {}
    today = pd.Timestamp(ref_date) if ref_date else pd.Timestamp.today().normalize()
    y = today - pd.Timedelta(days=1)
    max_items = max(3, int(cfg.get("max_items", 8)))   # 설정 '최대 줄 수' — 방 이름을 늘어놓는 줄(냉각기 급등·센서 새로 생김)에 쓴다 (v1.56.10, 전에는 읽기만 하고 안 썼음)
    lines = [f"[스마트팜 {today:%m/%d(%a)} 아침] 어제({y:%m/%d}) 기준"]
    # 0·1) 살균솥 · 냉각실 (공정 경고)
    try:
        PA = A.process_alerts(y, y)
    except Exception:
        PA = pd.DataFrame()
    ster = PA[PA["분류"] == "살균 지연"] if len(PA) else pd.DataFrame()
    cool = PA[PA["분류"].isin(["냉각 느림", "냉각실 과냉"])] if len(PA) else pd.DataFrame()
    # 살균솥: 어제 사이클 중 중단·미완료·2차 유지 부족
    try:
        from . import etl_retort
        CY = etl_retort.load_cycles()
        cy = CY[(CY.date == y) & (CY["구분"] != "액탱크")] if not CY.empty else pd.DataFrame()
        bad = []
        for _, r in cy.iterrows():
            f_ = []
            if not r["완료"]: f_.append("미완료")
            if r.get("중단횟수", 0) > 0: f_.append(f"중단 {int(r['중단횟수'])}회")
            if r["완료"] and r["2차유지분"] < 55: f_.append(f"2차 유지 {r['2차유지분']:.0f}분")
            if r["완료"] and r["2차유지온도"] < 116.5: f_.append(f"2차 {r['2차유지온도']:.1f}℃")
            if f_: bad.append(f"{r.unit} {r.start:%H:%M}: " + " · ".join(f_))
    except Exception:
        bad = []
    if len(ster) or bad:
        lines.append(f"■ 살균솥 {len(ster) + len(bad)}건")
        for b in bad[:4]:
            lines.append(f"- {b}")
        for _, r in ster.head(4).iterrows():
            lines.append(f"- {r['방']}: {r['내용']}")
    else:
        lines.append("■ 살균솥: 이상 없음")
    # 솥 단위 입병 기록이 끊겨 있으면 '입병 끝 → 살균 시작 대기'는 판정하지 못한 것이다 — 조용히 '이상 없음'으로 두지 않는다 (v1.41.0)
    try:
        ls = A.loads_status(today)
        if ls.get("끊김"):
            lines.append("  ※ 솥 단위 입병 기록이 " + (f"{ls['입병']:%m/%d} 입병분에서 끊김" if ls.get("입병") is not None else "없음") + " — 살균 대기·접종 배지온도는 확인 못 함")
    except Exception:
        pass
    if len(cool):
        lines.append(f"■ 냉각실 {len(cool)}건")
        for _, r in cool.head(4).iterrows():
            lines.append(f"- {r['방']}: {r['내용']}")
    else:
        lines.append("■ 냉각실: 이상 없음")
    # 2) 냉각기 가동률 상승 (모든 재배사)
    try:
        surge = cooler_surge(y)
    except Exception:
        surge = []
    if surge:
        lines.append(f"■ 냉각기 가동률 급등 {len(surge)}개 방 (평소 대비)")
        lines.append("- " + ", ".join(f"{room} {c * 100:.0f}%({why} {m * 100:.0f}%)" for room, c, m, why in surge[:max_items]) + (" 외" if len(surge) > max_items else ""))
        lines.append("  (같은 방·같은 사이클 일차의 이전 배치들과 비교, 이틀 연속이거나 크게 높은 방만 — 냉동기 가스 부족·고장 의심)")
    else:
        lines.append("■ 냉각기 가동률: 평소 수준")
    # 3) 센서 이상 (어제)
    try:
        env = A.env_daily()
        e = env[~env.room.isin(C.MONITOR_EXCLUDE)]
        # 습도 포화(101~115%)·냉각실 뜨거운 솥은 센서 이상이 아님 (이상 감시와 같은 기준)
        sb, _ = A.sensor_fault_minutes(e)
        is_bad = sb > C.RULES.get("sensor_bad_min", 30)
        bad_y = set(e[(e.date == y) & is_bad].room)
        bad_prev = set(e[(e.date < y) & (e.date >= y - pd.Timedelta(days=7)) & is_bad].room)
        new_bad = sorted(bad_y - bad_prev); cont = sorted(bad_y & bad_prev)
        last = e.groupby("room").date.max(); active = e[e.date > y - pd.Timedelta(days=30)].groupby("room").run.mean()
        stale = sorted(r for r, d in last.items() if (y - d).days >= 2 and active.get(r, 0) > 0.2 and r not in C.UNLINKED_ROOMS)
    except Exception:
        new_bad, cont, stale = [], [], []
    if new_bad or stale:
        parts = []
        if new_bad: parts.append("새로 생김: " + ", ".join(new_bad[:max_items]) + (" 외" if len(new_bad) > max_items else ""))
        if stale: parts.append("기록 끊김: " + ", ".join(stale[:6]) + (" 외" if len(stale) > 6 else ""))
        if cont: parts.append(f"계속 {len(cont)}개 방")
        lines.append("■ 센서 이상 — " + " / ".join(parts))
    elif cont:
        lines.append(f"■ 센서 이상: 새로 생긴 건 없음 (계속 {len(cont)}개 방: " + ", ".join(cont[:5]) + (" 외)" if len(cont) > 5 else ")"))
    else:
        lines.append("■ 센서: 이상 없음")
    # 3-1) 입상한 방인데 유니팜 자료 없음 (v1.46.0) — 새송이 재배사로 옮긴 팽이 방은 쉬던 방이라 위 '기록 끊김'(최근 가동률)으로는 안 잡힌다
    try:
        ND = A.stocked_no_data(today)
    except Exception:
        ND = pd.DataFrame()
    if len(ND):
        lines.append(f"■ 유니팜 자료 없음 — 입상한 방 {len(ND)}개 (제어반·통신 확인)")
        for _, r in ND.head(6).iterrows():
            lines.append(f"- {r['방']}: {r['내용']}")
        if len(ND) > 6:
            lines.append(f"- 외 {len(ND) - 6}개 방")
    # 4) 오늘 날씨
    fc = forecast_today(today)
    if fc:
        lines.append(f"■ 오늘 날씨: {fc}")
    site = cfg.get("site") or ""
    if site:
        lines.append(site)
    return "\n".join(lines)


# ───────────── PC카톡 창에 쓰기 (Windows 전용) ─────────────
def _win():
    try:
        import win32gui, win32con, win32api  # noqa
        return win32gui, win32con
    except ImportError:
        raise RuntimeError("pywin32 가 없습니다. 메인PC에서 `pip install pywin32` 후 다시 실행하세요.")


def _norm(t):
    """방 이름 견주기용: 띄어쓰기를 모두 빼고 소문자로. '연우 /진성' 과 '연우/진성' 을 같은 이름으로 본다."""
    return "".join(str(t or "").split()).lower()


def _windows(win32gui):
    """지금 떠 있는 창 [(hwnd, 제목, 클래스)] — 제목 있는 최상위 창만."""
    out = []
    def cb(h, _):
        try:
            t = win32gui.GetWindowText(h)
            if t:
                out.append((h, t, win32gui.GetClassName(h)))
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    return out


def _find_room(win32gui, room):
    """채팅방 창 찾기 (v1.56.2). 제목이 방 이름과 똑같은 창 → 띄어쓰기만 다른 창 → 방 이름으로 시작하는(또는 방 이름이 그 제목으로 시작하는) 창 하나.
    예전에는 글자 하나·띄어쓰기 하나만 달라도 못 찾았다."""
    hwnd = win32gui.FindWindow(None, room)
    if hwnd:
        return hwnd
    key = _norm(room)
    if not key:
        return 0
    W = [(h, t) for h, t, c in _windows(win32gui) if c.startswith("EVA_") or _norm(t) == key]
    same = [h for h, t in W if _norm(t) == key]
    if same:
        return same[0]
    near = [h for h, t in W if len(_norm(t)) >= 4 and (_norm(t).startswith(key) or key.startswith(_norm(t)))]
    return near[0] if len(near) == 1 else 0


def _input_box(win32gui, hwnd):
    """채팅방 창의 글 입력칸. 카톡 버전에 따라 클래스 이름이 조금씩 달라 RICHEDIT 계열을 차례로 찾는다."""
    for cls in ("RICHEDIT50W", "RichEdit50W", "RichEdit20W", "RICHEDIT60W"):
        e = win32gui.FindWindowEx(hwnd, None, cls, None)
        if e:
            return e
    found = []
    def cb(h, _):
        try:
            if win32gui.GetClassName(h).upper().startswith("RICHEDIT"):
                found.append(h)
        except Exception:
            pass
        return True
    try:
        win32gui.EnumChildWindows(hwnd, cb, None)
    except Exception:
        pass
    return found[0] if found else 0


def _open_room(win32gui, win32con, room, wait=6.0):
    """카톡 메인 창의 검색칸에 방 이름을 넣고 Enter → 채팅방 창이 열린다."""
    main = win32gui.FindWindow("EVA_Window_Dblclk", None) or win32gui.FindWindow(None, "카카오톡")
    if not main:
        raise RuntimeError("PC카카오톡 창을 찾지 못했습니다. 카카오톡이 로그인된 채 켜져 있어야 합니다.")
    # 메인 창의 검색 Edit
    edit = win32gui.FindWindowEx(main, None, "Edit", None)
    if not edit:
        # 하위 창 안에 있는 경우
        found = []
        def cb(h, _):
            if win32gui.GetClassName(h) == "Edit":
                found.append(h)
        win32gui.EnumChildWindows(main, cb, None)
        edit = found[0] if found else 0
    if not edit:
        raise RuntimeError("카카오톡 메인 창의 검색칸을 찾지 못했습니다. 채팅방을 한 번 더블클릭해 따로 열어 두세요.")
    win32gui.SendMessage(edit, win32con.WM_SETTEXT, 0, room)
    time.sleep(0.5)
    win32gui.PostMessage(edit, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
    win32gui.PostMessage(edit, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
    t0 = time.time()
    while time.time() - t0 < wait:
        h = _find_room(win32gui, room)
        if h:
            time.sleep(0.8)
            return h
        time.sleep(0.4)
    return 0


def _box_len(win32gui, win32con, edit):
    return win32gui.SendMessage(edit, win32con.WM_GETTEXTLENGTH, 0, 0)


def _box_text(edit):
    """입력칸에 지금 들어 있는 글. 못 읽으면 None.
    요즘 PC카톡은 빈 입력칸에 안내 문구('메시지 입력')가 글로 들어 있어 글자 수가 0 이 아니다 — 그래서 '비었나'가 아니라 '우리 글이 아직 있나'로 본다."""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p]
        u.SendMessageW.restype = ctypes.c_ssize_t
        n = int(u.SendMessageW(edit, 0x000E, 0, None))            # WM_GETTEXTLENGTH
        buf = ctypes.create_unicode_buffer(n + 2)
        u.SendMessageW(edit, 0x000D, n + 1, buf)                  # WM_GETTEXT
        return buf.value
    except Exception:
        return None


def _still_there(win32gui, win32con, edit, body):
    """우리가 넣은 글이 입력칸에 아직 남아 있나 (남아 있으면 안 보내진 것)."""
    cur = _box_text(edit)
    if cur is None:                                            # 글을 못 읽으면 예전처럼 글자 수로
        return _box_len(win32gui, win32con, edit) != 0
    key, now = _norm(body), _norm(cur)
    return bool(now) and (now == key or key[:12] in now)


def _session_locked():
    """윈도우가 알려 주는 '이 로그인 자리가 잠겼나' (v1.56.7). True/False, 알 수 없으면 None."""
    try:
        import ctypes, struct
        from ctypes import wintypes
        w = ctypes.windll.wtsapi32
        f = w.WTSQuerySessionInformationW
        f.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        f.restype = wintypes.BOOL
        w.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        buf = ctypes.c_void_p()
        n = wintypes.DWORD(0)
        if not f(None, 0xFFFFFFFF, 25, ctypes.byref(buf), ctypes.byref(n)):       # 지금 자리, WTSSessionInfoEx
            return None
        try:
            if n.value < 20:
                return None
            raw = ctypes.string_at(buf.value, 20)
            if struct.unpack_from("<I", raw, 0)[0] != 1:
                return None
            me = wintypes.DWORD(0)
            k = ctypes.windll.kernel32
            if not k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(me)):
                return None
            # 자리 번호가 든 곳으로 칸 위치를 확인한다(64비트에서는 8, 아니면 4) — 맞는 곳이 없으면 믿지 않는다
            for off in (8, 4):
                if struct.unpack_from("<I", raw, off)[0] == me.value:
                    flags = struct.unpack_from("<I", raw, off + 8)[0]
                    return True if flags == 0 else False if flags == 1 else None      # 0 잠김 · 1 풀림
            return None
        finally:
            w.WTSFreeMemory(buf)
    except Exception:
        return None


def _proc_name(hwnd):
    """그 창을 띄운 프로그램 파일 이름(예: LockApp.exe). 모르면 ''. 창 제목은 읽지 않는다."""
    try:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, pid.value)                  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            b = ctypes.create_unicode_buffer(520)
            n = wintypes.DWORD(520)
            if k.QueryFullProcessImageNameW(h, 0, b, ctypes.byref(n)):
                return os.path.basename(b.value)
        finally:
            k.CloseHandle(h)
    except Exception:
        pass
    return ""


def _lock_app_front():
    """맨 앞 창이 윈도우 잠금 화면(LockApp.exe)인가."""
    try:
        import ctypes
        fg = ctypes.windll.user32.GetForegroundWindow()
        return bool(fg) and _proc_name(fg).lower() in ("lockapp.exe", "logonui.exe")
    except Exception:
        return False


def _screen_locked():
    """윈도우 화면이 잠겨 있나. True/False, 알 수 없으면 None.
    잠겨 있으면 실제 키를 누를 수 없어 카톡을 보낼 방법이 없다.
    v1.56.5 의 '입력 화면 바꾸기(SwitchDesktop)' 확인은 잠금 화면이 떠 있어도 '풀림'으로 나오는 경우가 있어(12/19),
    v1.56.7 부터 윈도우가 알려 주는 잠금 표시 → 맨 앞 창이 잠금 화면인지 → 예전 확인 순으로 본다."""
    s = _session_locked()
    if s is True:
        return True
    if _lock_app_front():
        return True
    old = None
    try:
        import ctypes
        u = ctypes.windll.user32
        h = u.OpenInputDesktop(0, False, 0x0100)          # DESKTOP_SWITCHDESKTOP
        if not h:
            old = True
        else:
            try:
                old = not bool(u.SwitchDesktop(h))
            finally:
                u.CloseDesktop(h)
    except Exception:
        old = None
    if old is True:
        return True
    return s if s is not None else old


def _enter_attached(win32gui, win32con, hwnd, edit):
    """방법 2: 창을 '활성'으로 알리고 입력 스레드를 붙인 뒤, 스캔 코드가 든 Enter 를 보낸다(그냥 보낸 Enter 를 무시하는 카톡 버전용)."""
    import ctypes, win32api, win32process
    u = ctypes.windll.user32
    lp = (u.MapVirtualKeyW(win32con.VK_RETURN, 0) << 16) | 1
    tid = win32process.GetWindowThreadProcessId(edit)[0]
    cur = win32api.GetCurrentThreadId()
    win32gui.SendMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
    att = u.AttachThreadInput(cur, tid, True)
    try:
        win32gui.PostMessage(edit, win32con.WM_KEYDOWN, win32con.VK_RETURN, lp)
        time.sleep(0.05)
        win32gui.PostMessage(edit, win32con.WM_KEYUP, win32con.VK_RETURN, lp | 0xC0000000)
    finally:
        if att:
            u.AttachThreadInput(cur, tid, False)


def _focus_room(win32gui, win32con, hwnd, edit):
    """채팅방 창을 맨 앞으로 가져오고 입력칸에 커서를 둔다. 실제로 그렇게 됐을 때만 True — 아니면 키를 누르지 않는다(엉뚱한 창에 글이 들어가지 않게)."""
    import ctypes, win32api, win32process
    from ctypes import wintypes
    u = ctypes.windll.user32
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.3)
    cur = win32api.GetCurrentThreadId()
    fg = win32gui.GetForegroundWindow()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    tid = win32process.GetWindowThreadProcessId(edit)[0]
    a1 = u.AttachThreadInput(cur, fg_tid, True) if fg_tid and fg_tid != cur else 0
    try:
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
    finally:
        if a1:
            u.AttachThreadInput(cur, fg_tid, False)
    time.sleep(0.3)
    if win32gui.GetForegroundWindow() != hwnd:          # 윈도우가 막으면 Alt 를 한 번 눌렀다 떼고 다시
        u.keybd_event(win32con.VK_MENU, 0, 0, 0)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        u.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.3)
    if win32gui.GetForegroundWindow() != hwnd:          # v1.56.6: 화면 없이 도는 갱신 작업에서는 위 두 방법이 막혀서(12/19 08:31) 두 가지를 더 해 본다
        try:
            u.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
        time.sleep(0.4)
    if win32gui.GetForegroundWindow() != hwnd:          # 창을 내렸다 다시 올리면 윈도우가 그 창을 앞에 둔다
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            time.sleep(0.3)
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.4)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.3)
    if win32gui.GetForegroundWindow() != hwnd:
        return False
    a2 = u.AttachThreadInput(cur, tid, True) if tid != cur else 0
    try:
        try:
            win32gui.SetFocus(edit)
        except Exception:
            pass
    finally:
        if a2:
            u.AttachThreadInput(cur, tid, False)
    time.sleep(0.2)

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]
    gi = GUITHREADINFO(); gi.cbSize = ctypes.sizeof(GUITHREADINFO)
    if not u.GetGUIThreadInfo(tid, ctypes.byref(gi)):
        return False
    return int(gi.hwndFocus or 0) == int(edit)


def _front_info(win32gui):
    """창을 앞으로 못 가져왔을 때 까닭을 짐작할 단서: 지금 맨 앞 창의 종류(클래스 이름 — 제목은 적지 않는다)와 화면 보호기 여부."""
    bits = []
    try:
        fg = win32gui.GetForegroundWindow()
        bits.append("맨 앞 창 종류 " + (win32gui.GetClassName(fg) if fg else "없음"))
        pn = _proc_name(fg) if fg else ""
        if pn:
            bits.append("프로그램 " + pn)
    except Exception:
        pass
    try:
        import ctypes
        b = ctypes.c_int(0)
        if ctypes.windll.user32.SystemParametersInfoW(0x0072, 0, ctypes.byref(b), 0):      # SPI_GETSCREENSAVERRUNNING
            bits.append("화면 보호기 " + ("켜짐" if b.value else "꺼짐"))
    except Exception:
        pass
    return ", ".join(bits)


def _key(u, win32con, vk, ctrl=False):
    if ctrl:
        u.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
    u.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    u.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
    if ctrl:
        u.keybd_event(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.15)


def _paste_and_enter(win32gui, win32con, edit, text):
    """방법 4: 글을 클립보드에 넣고 입력칸에 Ctrl+A → Ctrl+V → Enter 를 실제 키로 누른다(사람이 붙여 넣어 보내는 것과 같음). 클립보드는 되돌린다."""
    import ctypes, win32clipboard
    u = ctypes.windll.user32
    old = None
    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            old = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text.replace("\r\n", "\n").replace("\n", "\r\n"))
    finally:
        win32clipboard.CloseClipboard()
    try:
        _key(u, win32con, ord("A"), ctrl=True)
        _key(u, win32con, ord("V"), ctrl=True)
        time.sleep(0.3)
        _key(u, win32con, win32con.VK_RETURN)
    finally:
        time.sleep(0.3)
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                if old is not None:
                    win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, old)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass


def send_pc(room, text, retry=2):
    """채팅방 창(제목 ≈ room)의 입력칸에 text 를 넣고 보낸다. 반환: 보낸 방법 이름.
    v1.56.4: 보내졌는지는 '입력칸이 비었나'가 아니라 '우리 글이 입력칸에 아직 있나'로 본다(빈 칸에 안내 문구가 글로 들어 있어, 보내 놓고도
    안 보내진 줄 알고 다음 방법으로 한 번 더 보내던 문제).
    v1.56.3: 요즘 PC카톡은 글을 넣어 주기만 하면 '전송'이 눌리지 않는 상태로 남고 Enter 도 안 먹는 경우가 있어, 방법을 차례로 바꿔 가며 보낸다.
      1) 글 넣고 Enter 보내기(예전 방식)  2) 창을 활성으로 알리고 Enter  3) 창을 앞으로 가져와 실제 Enter 키  4) 붙여넣기(Ctrl+V) 후 실제 Enter 키
    매번 우리 글이 입력칸에서 사라졌는지 보고, 사라졌으면(= 보내졌으면) 거기서 끝낸다 — 두 번 보내지 않는다. 3·4 는 화면이 잠겨 있으면 못 한다.
    끝까지 안 되면 입력칸을 비워 두고(남은 글이 나중에 실수로 보내지지 않게) 왜 안 됐는지 알려 준다."""
    win32gui, win32con = _win()
    hwnd = _find_room(win32gui, room) or _open_room(win32gui, win32con, room)
    if not hwnd:
        raise RuntimeError(f"채팅방 창 '{room}' 을 찾지 못했습니다. 카톡에서 그 방을 더블클릭해 창으로 열어 두고 다시 해 보세요.")
    edit = _input_box(win32gui, hwnd)
    if not edit:
        raise RuntimeError("채팅방 입력칸을 찾지 못했습니다 (카톡 버전이 바뀌었을 수 있음).")
    body = text.replace("\r\n", "\n").replace("\n", "\r\n")
    why = []

    def sent(wait=0.8):
        time.sleep(wait)
        return not _still_there(win32gui, win32con, edit, body)

    def put():
        win32gui.SendMessage(edit, win32con.WM_SETTEXT, 0, body)
        time.sleep(0.4)

    # 1) 예전 방식
    put()
    win32gui.PostMessage(edit, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
    win32gui.PostMessage(edit, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
    if sent():
        return "1 글 넣고 Enter"
    why.append("1) Enter 를 보냈지만 그대로")
    # 2) 활성 알림 + 스캔 코드 Enter
    try:
        _enter_attached(win32gui, win32con, hwnd, edit)
        if sent():
            return "2 창 활성 뒤 Enter"
        why.append("2) 창 활성 뒤 Enter 도 그대로")
    except Exception as e:
        why.append(f"2) {type(e).__name__}: {str(e)[:80]}")
    # 3)·4) 창을 앞으로 가져와 실제 키
    try:
        import ctypes
        u = ctypes.windll.user32
        back = win32gui.GetForegroundWindow()
        if _screen_locked() is True:
            why.append("3) 윈도우 화면이 잠겨 있어 실제 키를 누를 수 없음(잠금을 풀어 두어야 보낼 수 있음)")
        elif _focus_room(win32gui, win32con, hwnd, edit):
            try:
                _key(u, win32con, win32con.VK_RETURN)
                if sent():
                    return "3 실제 Enter 키"
                why.append("3) 실제 Enter 키도 그대로")
                if win32gui.GetForegroundWindow() == hwnd:
                    _paste_and_enter(win32gui, win32con, edit, body)
                    if sent():
                        return "4 붙여넣기 뒤 Enter 키"
                    why.append("4) 붙여넣고 Enter 키를 눌러도 그대로")
                else:
                    why.append("4) 도중에 다른 창이 앞으로 와서 그만둠")
            finally:
                try:
                    if back and back != hwnd and win32gui.IsWindow(back):
                        win32gui.SetForegroundWindow(back)
                except Exception:
                    pass
        else:
            why.append("3) 채팅방 창을 맨 앞으로 가져오지 못함(" + (_front_info(win32gui) or "까닭 모름") + ")")
    except Exception as e:
        why.append(f"3·4) {type(e).__name__}: {str(e)[:80]}")
    try:
        if _still_there(win32gui, win32con, edit, body):
            win32gui.SendMessage(edit, win32con.WM_SETTEXT, 0, "")    # 남은 글은 지운다
    except Exception:
        pass
    raise RuntimeError("보내지 못했습니다 — " + " / ".join(why) + ". PC카톡이 잠금 모드이거나 화면이 잠겨 있지 않은지 확인하세요.")


def diagnose(room):
    """보내지 않고 연결 상태만 본다 (v1.56.2) → [(항목, 결과, 정상 여부)]. 앱 데이터 관리 → 카톡 알림 → '연결 점검(보내지 않음)'.
    다른 채팅방 이름은 드러내지 않는다 — 방 이름과 비슷한 창 제목만 보여 준다."""
    rows = []
    try:
        win32gui, win32con = _win()
    except RuntimeError as e:
        return [("pywin32", str(e), False)]
    rows.append(("pywin32", "설치돼 있음", True))
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        sid = ctypes.c_ulong(0)
        k32.ProcessIdToSessionId(k32.GetCurrentProcessId(), ctypes.byref(sid))
        con = k32.WTSGetActiveConsoleSessionId()
        rows.append(("앱이 도는 자리", f"세션 {sid.value} (화면이 보이는 세션 {con})",
                     sid.value == con))
    except Exception as e:
        rows.append(("앱이 도는 자리", f"확인 못 함: {type(e).__name__}", True))
    lk = _screen_locked()
    rows.append(("화면 잠금", "잠겨 있음 — 이 상태에서는 보낼 수 없습니다(실제 키를 누를 수 없음)" if lk else "확인 못 함" if lk is None else "풀려 있음", lk is not True))
    fi = _front_info(win32gui)
    if fi:
        rows.append(("지금 맨 앞 창", fi + " (창 제목은 읽지 않음)", True))
    W = _windows(win32gui)
    rows.append(("보이는 창", f"{len(W)}개", len(W) > 0))
    eva = [(h, t) for h, t, c in W if c.startswith("EVA_")]
    main = win32gui.FindWindow("EVA_Window_Dblclk", None) or win32gui.FindWindow(None, "카카오톡")
    rows.append(("PC카카오톡", f"켜져 있음 (카톡 창 {len(eva)}개)" if (main or eva) else "창을 찾지 못함 — 카카오톡이 로그인된 채 켜져 있어야 합니다", bool(main or eva)))
    key = _norm(room)
    alike = [t for h, t in eva if key and (_norm(t)[:4] == key[:4] or key in _norm(t) or _norm(t) in key) and len(_norm(t)) >= 2 and t != "카카오톡"]
    hwnd = _find_room(win32gui, room) if key else 0
    if hwnd:
        t = win32gui.GetWindowText(hwnd)
        rows.append(("채팅방 창", f"찾음 — 창 제목 '{t}'" + ("" if t == room else f" (적어 둔 이름 '{room}' 과 띄어쓰기 등이 조금 다르지만 같은 방으로 봄)"), True))
        box = _input_box(win32gui, hwnd)
        kids = []
        def cb(h, _):
            try:
                kids.append(win32gui.GetClassName(h))
            except Exception:
                pass
            return True
        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass
        if box:
            t_ = _box_text(box)
            rows.append(("입력칸 내용 읽기", "못 읽음(글자 수로만 확인)" if t_ is None else
                         (f"비어 있음(글자 0)" if not t_ else f"안내 문구가 글로 들어 있음('{t_}')" if _norm(t_) in ("메시지입력", "메시지를입력하세요") else f"쓰다 만 글이 있음({len(t_)}자)"), True))
        rows.append(("글 입력칸", "찾음" if box else "못 찾음 — 창 안의 칸 종류: " + (", ".join(sorted(set(kids))[:8]) or "없음"), bool(box)))
    else:
        rows.append(("채팅방 창", f"'{room}' 창이 안 열려 있음" + (" — 비슷한 창: " + ", ".join(f"'{t}'" for t in alike[:3]) if alike else " — 카톡에서 그 방을 더블클릭해 따로 창으로 열어 두세요"), False))
    return rows


def log(msg):
    try:
        with open(os.path.join(C.DATA_DIR, "_kakao_log.txt"), "a", encoding="utf-8") as f:
            f.write(f"{pd.Timestamp.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


STAMP = os.path.join(C.DATA_DIR, "_kakao_sent.txt")       # 아침 알림을 마지막으로 보낸 날짜 (하루 한 번만 보내려고)


def _sent_today():
    try:
        return open(STAMP, encoding="utf-8").read().strip() == f"{pd.Timestamp.now():%Y-%m-%d}"
    except OSError:
        return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    dry = "--dry-run" in argv
    cfg = load_config()
    # 오전에 갱신이 여러 번 돌아도(08:2x 판독 갱신, 09:00 정기 갱신 …) 아침 알림은 하루 한 번만 (v1.56.2). 다시 보내려면 --force
    if cfg and cfg.get("room") and not dry and "--test" not in argv and "--force" not in argv and _sent_today():
        print("(카톡 아침 알림은 오늘 이미 보냈습니다 — 다시 보내려면 --force)")
        return 0
    if "--test" in argv:
        text = argv[argv.index("--test") + 1] if len(argv) > argv.index("--test") + 1 else "[스마트팜] 카톡 알림 테스트"
    else:
        text = compose(cfg=cfg)
    if dry or not cfg or not cfg.get("room"):
        print(text)
        if not cfg or not cfg.get("room"):
            print(f"\n(카톡 설정이 없어 보내지 않았습니다: {CONFIG} — 앱 데이터 관리 → 카톡 알림에서 방 이름을 저장하세요)")
        return 0
    try:
        how = send_pc(cfg["room"], text)
        print(f"보냄 → '{cfg['room']}' ({len(text.splitlines())}줄, 방법 {how})"); log(f"보냄 → {cfg['room']} (방법 {how}): {text.splitlines()[0]}")
        if "--test" not in argv:
            try:
                with open(STAMP, "w", encoding="utf-8") as f:
                    f.write(f"{pd.Timestamp.now():%Y-%m-%d}")
            except OSError:
                pass
        return 0
    except Exception as e:
        print(f"실패: {e}"); log(f"실패: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
