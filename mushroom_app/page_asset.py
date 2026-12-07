# -*- coding: utf-8 -*-
"""'자산 분석' 페이지 (최고관리자 전용, v1.44.0).

메인PC 에 따로 있는 개인용 앱(Downloads\\자산분석\\asset_app.py — 가계부 백업으로 통장 잔액·현금흐름·대출·손익분기·버티기)을
통합관리 시스템 안에서 그대로 돌린다. 코드는 그 폴더의 것을 그때그때 읽어 쓰므로 자산 분석 앱을 고치면 여기도 같이 바뀐다.
- 그 앱은 원래 메인PC 에서만 열리는(127.0.0.1:8510, 로그인 없음) 화면이다. 여기서는 통합관리 로그인 + 최고관리자 등급으로 막는다.
- asset_app.py 는 __embedded__ 가 켜져 있으면 페이지 설정을 건너뛰고 사이드바 대신 본문 펼침 상자를 쓴다.
- 계좌번호는 그 앱이 처음부터 쓰지 않는다(통장은 6자리 id·별칭으로만 구분).
"""
import os, sys
import streamlit as st

from . import config as C, auth

_CODE = {}          # 경로 → (수정시각, 컴파일한 코드)


def _code(path):
    m = os.path.getmtime(path)
    hit = _CODE.get(path)
    if not hit or hit[0] != m:
        with open(path, encoding="utf-8") as f:
            _CODE[path] = (m, compile(f.read(), path, "exec"))
    return _CODE[path][1]


def render(me):
    if not auth.is_super(me):                      # 메뉴에도 안 보이지만 한 번 더 막는다
        st.title("자산 분석")
        st.error("최고관리자만 볼 수 있습니다."); return
    d = getattr(C, "ASSET_APP_DIR", "")
    path = os.path.join(d, "asset_app.py")
    if not os.path.exists(path):
        st.title("자산 분석")
        st.info(f"자산 분석 앱을 찾지 못했습니다: `{path}`"); return
    if d not in sys.path:
        sys.path.insert(0, d)                      # asset_app 이 같은 폴더의 mm_assets·breakeven·loans·tab_* 를 그냥 import 한다
    try:
        exec(_code(path), {"__name__": "asset_app_embedded", "__file__": path, "__embedded__": True})
    except Exception as e:                         # st.stop()·st.rerun() 은 Exception 이 아니라 그대로 지나간다
        st.error(f"자산 분석 화면을 그리다 멈췄습니다: {type(e).__name__}: {e}")
        st.caption(f"코드: `{path}` — 메인PC 에서 자산분석_실행.bat 으로 따로 열어 같은 오류가 나는지 확인해 보세요.")
