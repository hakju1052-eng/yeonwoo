# -*- coding: utf-8 -*-
"""경로·재배동 매핑·상수. 환경변수 MUSHROOM_DATA_DIR 로 데이터 폴더를 바꿀 수 있다."""
import os

APP_NAME = "통합관리 시스템"          # 2026-10-08 스마트팜 분석 시스템 → 통합관리 시스템 (반가공 현황까지 함께 보므로)
APP_AUTHOR = "phj"
VERSION = "1.60.0"
SUPER_ADMINS = ("박학주",)          # 최고관리자(계정 관리) — 최고관리자가 한 명도 없을 때 이 계정을 자동으로 올린다(auth.ensure_super, v1.44.0)
# 최고관리자 전용 메뉴가 읽는 바깥 자료 (v1.44.0). HOME 은 아래에서 정해지므로 여기서는 직접 구한다.
ASSET_APP_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "자산분석")                                   # '자산 분석' — 그 폴더의 asset_app.py 를 그대로 돌린다(page_asset)
SOLAR_DB = os.path.join(os.path.expanduser("~"), "Downloads", "solar_monitor", "solar_monitor", "data", "solar.db")   # '태양광' — solar_monitor 가 모으는 DB(읽기 전용, page_solar)
SOLAR_PRICE = 197          # 발전 수익 = 발전량(kWh) × 이 값(원)
SOLAR_URL = "http://127.0.0.1:8787"   # solar_monitor 원래 대시보드(메인PC 에서만 열림). 수집기는 app_watch.ps1 이 꺼지면 다시 켠다(v1.56.9)
AI_MODEL = "claude-sonnet-4-5"   # AI 질문창 모델 (Anthropic API)
# AI 질문창 API 키 파일. 정확한 경로를 알면 AI_KEY_FILE 에 적는다(가장 먼저 본다).
# 비워두면 환경변수 ANTHROPIC_API_KEY → DATA_DIR → Downloads 바로 아래 폴더 순으로 AI_KEY_NAMES 이름을 찾는다.
AI_KEY_FILE = r""
# 팩스 판매원표 읽기 (경영 자료 › 출하 대사, v1.26.0): 이 날짜 이후 팩스만, 한 번 갱신에 최대 몇 개, 모델(비우면 AI_MODEL)
FAX_SINCE = "2026-08-01"
FAX_MAX_PER_RUN = 60
FAX_MODEL = ""
# 법인 구분 (v1.28.0) — 위에서부터 처음 맞는 규칙. (법인, 작물 또는 None, 거래처·시장 이름에 들어갈 글자들 또는 None)
# 시장 팩스의 출하자로 확인(2026-08~): 진성 = 팽이 전부 + 구리청과 새송이, 연우 = 서울·서부·대양·광주중앙 새송이, 피어리스 = 경인·인천 새송이.
# 시장 아닌 거래처(직거래·온라인)는 작물로: 팽이 → 진성, 새송이 → 연우.  중간에 바뀐 적이 있어 ENTITY_CONFIRMED_SINCE 전 달은 '추정'으로 표시.
ENTITY_RULES = [
    ("피어리스", "새송이", ("경인농산", "인천농산물")),
    ("진성", "새송이", ("구리청과",)),
    ("진성", "팽이", None),
    ("연우", "새송이", None),
]
ENTITY_ORDER = ["진성", "연우", "피어리스", "기타"]
ENTITY_CONFIRMED_SINCE = "2026-08-01"
# 대양청과 재정산 보전금 (v1.28.1): 경매가로 먼저 정산하고, 포장실 장부 비고 '재정산: 특120-10500' 의 약속 단가와의 차액에서
# 6% 를 뗀 금액을 '대양보전'으로 따로 입금(2026-09 8건 중 7건 원 단위 일치). 2만 원짜리 '대양보전'은 운송 지원금(경리 확인).
DAEYANG_BOJEON_RATE = 0.94
DAEYANG_TRANSPORT_AMOUNT = 20000
# 출하 대사: 출하 뒤 이 날수가 지나도 지급액·입금이 안 잡히면 🔴 확인 필요 (팩스를 받기 시작한 날부터) (v1.29.3)
MISSING_PAY_GRACE_DAYS = 3
MISSING_PAY_SINCE = "2026-08-13"
# 경영 자료 따로 띄우기 (v1.29.0): 본 앱(8501)에서 '경영 자료'를 누르면 같은 PC 의 다른 포트(office_port.txt, 없으면 8502)로 넘어간다.
OFFICE_SEPARATE = True
OFFICE_PORT = 8502
PREWARM = True        # 자료가 새로 들어오면 앱 서버가 뒤에서 무거운 화면(개요·배치·이상 감시·일일 확인·재고 대사)을 미리 계산 (v1.57.0). 문제가 생기면 False
MAIN_PORT = 8501
FAX_AUTO_API = False      # 갱신(etl_cli) 때 API 로 팩스를 읽을지. False 면 화면 버튼으로만 — 평소엔 Claude 예약 작업이 직접 읽는다 (v1.27.0)
AI_KEY_NAMES = ["anthropic_key.txt", "claude_api_key.txt", "claude_api.txt", "cluade_api.txt"]
SESSION_DAYS = 30                # 로그인 유지 기간(일). 0 으로 두면 유지 기능을 안 씀

HOME = os.path.expanduser("~")
DATA_DIR = os.environ.get("MUSHROOM_DATA_DIR") or os.path.join(HOME, "Downloads", "unifarm")
CACHE_DIR = os.path.join(DATA_DIR, "app_cache")

# 작업일지 원본 위치 (회사 공유드라이브). 경로가 없으면 DATA_DIR 아래 사본 폴더로 대체한다.
LOG_SOURCES = {
    "paengi": [r"Z:\안석구\송곡리 팽이 포장실\팽이일지", os.path.join(DATA_DIR, "팽이일지")],
    "ss":     [r"Z:\안석구\연우농원 새송이양송이\작업일지", os.path.join(DATA_DIR, "새송이일지")],
    "cult":   [r"Z:\배양센터\배양소관리(작업량)", os.path.join(DATA_DIR, "배양소일지")],
    # 연우농원 폴더 최상위의 요약 파일(새송이 방별 포장량.xlsx 등)
    "ss_extra": [r"Z:\안석구\연우농원 새송이양송이", os.path.join(DATA_DIR, "기타일지", "연우농원")],
    # 재배 관리자 폴더 (재배일보·원재료입고·전기세·가스)
    "kwon_paengi": [r"Z:\권석현\팽이", os.path.join(DATA_DIR, "기타일지", "권석현_팽이")],
    "kwon_ss": [r"Z:\권석현\새송이", os.path.join(DATA_DIR, "기타일지", "권석현_새송이")],
    # 재배 관리자(정규철) 작업 일지: 입병(솥 단위) 종합관리·매출분석 — 2026-11 퇴사로 더 갱신되지 않음(과거분).
    #   그 뒤 솥 기록은 kwon_paengi 의 팽이재배일보 '종합관리' 시트, 매출은 포장실 상세일지 출고 합계로 잇는다 (v1.41.0)
    "jung_paengi": [r"Z:\정규철\작업 일지\팽이버섯", os.path.join(DATA_DIR, "기타일지", "정규철_팽이")],
    "jung_ss": [r"Z:\정규철\작업 일지\새송이 작업 일지", os.path.join(DATA_DIR, "기타일지", "정규철_새송이")],
    # 배양센터 최상위 파일 (종균 관리 대장·배양실 작업 일지)
    "cult_extra": [r"Z:\배양센터", os.path.join(DATA_DIR, "기타일지", "배양센터")],
    # 살균솥 PC의 기록 폴더(데이터수집, *.cld). mirror_nas.bat 이 공유폴더를 Downloads\unifarm\살균솥 으로 복사한다
    # (네트워크 경로를 직접 넣으면 PC가 꺼져 있을 때 앱이 느려지므로 사본 폴더만 읽는다)
    "retort": [os.path.join(DATA_DIR, "살균솥")],
    # 경리(사무실) 자료 — '경영 자료' 페이지(관리자 전용). SynologyDrive_사본_갱신.bat 이 경리 PC 바탕화면
    # (\\SERA-DESK\Users\jinsung3\Desktop, 시놀로지 동기화가 늦어 2026-10-15 부터 직접)에서 복사한 사본을 먼저 읽는다.
    # 팩스 스캔(스캔\)도 경리 PC 공유 \\SERA-DESK\스캔 에서 사본으로 복사한다(v1.30.4).
    "office": [os.path.join(HOME, "Downloads", "SynologyDrive_사본"), r"Z:\사무실\SynologyDrive"],
}
# 경영 자료 '다시 읽기' 때 먼저 돌리는 복사 배치 (경리 PC 바탕화면 → 사본, 스캔은 시놀로지 → 사본)
OFFICE_COPY_BAT = os.path.join(HOME, "Downloads", "SynologyDrive_사본_갱신.bat")
# 자료실 페이지에 보여줄 폴더 (이름: 경로 목록 — 앞에서부터 있는 것을 씀; 앱은 로그온 세션에서 돌아 Z:를 직접 읽을 수 있다)
#   하위 폴더(예: 26년 월 마감보고\8월\)까지 2단계 내려가며 찾는다. 앱에서 올린 파일은 DATA_DIR\자료실 에 저장
# 연도가 들어간 폴더는 '올해·작년' 두 해를 자동으로 잡는다(v1.56.10 — 2027-01 에 폴더가 바뀌어도 고칠 필요 없음).
#   올해 폴더가 아직 없으면 그 칸은 비어 보이고, 작년 칸에서 12월 보고(1월 초에 작년 폴더에 올라옴)를 본다.
_Y = __import__("datetime").date.today().year
DOC_SOURCES = {
    **{f"팽이 월간 종합보고 (포장실 {y}년)": [rf"Z:\안석구\송곡리 팽이 포장실\팽이일지\{y}년\결산자료",
                                         # 사본(Z: 가 없을 때): 2026년 것은 예전부터 연도 없는 폴더, 2027년부터는 연도 폴더(mirror_nas.bat 5c)
                                         os.path.join(DATA_DIR, "기타일지", "월간보고_팽이", *([] if y == 2026 else [f"{y}년"]))]
       for y in (_Y, _Y - 1)},
    "새송이 월간 보고": [r"Z:\안석구\연우농원 새송이양송이\작업일지\2026년\2026년 결산", os.path.join(DATA_DIR, "기타일지", "월간보고_새송이")],   # 새송이는 2026-11 로 끝남 — 2026년 그대로
    "월말 보고 (재배)": [r"Z:\권석현\월말보고", os.path.join(DATA_DIR, "기타일지", "권석현_월말보고")],
    f"월 마감보고 (배양센터 {_Y % 100}년)": [rf"Z:\배양센터\{_Y % 100}년 월 마감보고", os.path.join(DATA_DIR, "기타일지", "배양센터_마감보고", f"{_Y % 100}년")],
    f"월 마감보고 (배양센터 {(_Y - 1) % 100}년)": [rf"Z:\배양센터\{(_Y - 1) % 100}년 월 마감보고", os.path.join(DATA_DIR, "기타일지", "배양센터_마감보고", f"{(_Y - 1) % 100}년")],
    "자동 보고서 (주간·월간)": [os.path.join(DATA_DIR, "분석결과", "01_리포트")],
    "앱에서 올린 자료": [os.path.join(DATA_DIR, "자료실")],
}
DOC_EXT = (".pptx", ".pptm", ".ppt", ".pdf", ".xlsx", ".xls", ".docx", ".hwp", ".mp4", ".png", ".jpg")
DOC_DEPTH = 2            # 하위 폴더 몇 단계까지 볼지
DOC_MAX_MB = 300         # 이보다 큰 파일은 목록에만 표시(내려받기 버튼 없음)

# 사건 기록 — 관리 방식·설비가 바뀐 날. 추이 그래프에 점선으로 표시되고 병목 찾기의 기간 나누기에 쓰인다. (날짜, 짧은 이름, 설명)
EVENTS = [
    ("2026-04-09", "새송이 관리자 교체", "새송이 재배 설정값 운영 방식 변경(설정값 제어 본격 사용)"),
    ("2026-07-01", "팽이 억제 스케줄 변경", "발이실 억제 하강 일차가 11→12일차 시작으로 늦춰짐(추정)"),
    ("2026-08-15", "솥단위 중간소독 시작", "접종 시 솥 단위 중간 소독 시작 (배양센터 8월 마감보고)"),
    ("2026-08-25", "지하수 사용 중단", "접종기 세척수를 지하수→상수도로 전환. 지하수(저수탱크) 세균이 계절 따라 늘어 노즐 주위 오염 유발 (배양센터 8월 마감보고 결론)"),
    ("2026-08-26", "접종기 마개기 분해 청소", "접종기 부품 사이 오염물 제거"),
    ("2026-09-03", "접종기 마개기 멸균 사용", "접종 마개기·병 고정 클램프 100℃ 60분 살균 소독 후 사용"),
    ("2026-10-05", "팽이 접종분 오염(약 1만 병)", "10/5 병 접종분 약 1만 병 오염 추정. 탱크 11호(PF5/T-260928-1)가 추석 연휴로 9/23 살균·냉각 후 5일 뒤 탱크 접종됨(담당자 확인)"),
]

# 농장 위치 (외부 날씨 자료용). 충북 음성군 감곡면 일대 — 이천 장호원과 인접
FARM_LATLON = (37.08, 127.63)
FARM_PLACE = "충북 음성(감곡) 부근"
WEATHER_START = "2025-01-01"        # 날씨를 이 날짜부터 받아 둔다 (일지가 2025년부터 있음)

# 살균 기록 요약에서 '이 값 이상 유지한 시간(분)'을 계산할 기준값 (온도 ℃ 기준)
RETORT_LEVELS = [100, 115, 118, 121]

# 전기 계량기 → 원가 배분 역할. 월말보고 산식과 맞춤 (전기세.xlsx 의 계량기 명칭과 실제 용도가 다를 수 있음)
#   팽이생육: 팽이 입병수로 나눔 / 새송이생육: 새송이 입병수 / 배양공통: 두 작물 입병수 합으로 나눔 / 기타: 원가 제외
METER_ROLE = {"팽이배양동": "팽이생육", "팽이발이동": "배양공통", "팽이생육동": "배양공통",
              "새송이1": "새송이생육", "새송이2": "새송이생육", "새송이3": "새송이생육", "기숙사": "기타", "사무실": "기타"}
LOG_MIN_YEAR = 2025            # 이 연도 폴더('YYYY년')부터 읽음
LEDGER_HIST_MIN_YEAR = 2024    # 시장 단가 '작년·올해 비교'용: 이 연도부터 LOG_MIN_YEAR 앞까지는 상세일지의 시장 출고 줄만 따로 읽어 둔다 (etl_office.ledger_history)
LOG_SKIP_DIRS = ("백업", "결산", "#recycle", "청과자료", "월간", "기타", "일지양식")   # 경로에 이 말이 있으면 건너뜀


def log_dir(kind):
    for d in LOG_SOURCES[kind]:
        if os.path.isdir(d):
            return d
    return LOG_SOURCES[kind][-1]

FARMS = {"1377": "연우1번재배사", "1378": "연우2번재배사", "1433": "진성팽이재배사"}
CROP = {"1377": "새송이", "1378": "새송이", "1433": "팽이"}

# 재배동 코드 → 방 이름
ROOM = {
    "1377": {**{f"{i:02d}": f"A{i:02d}" for i in range(1, 11)}, **{f"{i+10:02d}": f"B{i:02d}" for i in range(1, 11)}},
    "1378": {**{f"{i:02d}": f"C{i:02d}" for i in range(1, 11)}, **{f"{i+10:02d}": f"D{i:02d}" for i in range(1, 15)}},
    "1433": {**{f"{i:02d}": f"발이실{i:02d}" for i in range(1, 19)}, **{f"{i+18:02d}": f"생육실{i:02d}" for i in range(1, 13)},
             "31": "배양실1", "32": "배양실2", "33": "냉각1실", "34": "냉각실2"},
}
# 새송이 일지 표기 "2-3" → B03
SS_BLOCK = {"1": "A", "2": "B", "3": "C", "4": "D"}
# 새송이 재배사 → 팽이 전환 (2026-11~, 새송이 재배는 11월로 끝). 방 → 팽이를 처음 입상한 날 (v1.40.0).
# 이 날부터 그 방의 일지 '입상'은 팽이 — 새송이 배치·입상 병수·새송이 이상 감시에서 빼고 '새송이 재배사 팽이'로 따로 본다.
# 업무일지(권석현)의 '새송이2-1번 팽이11520병 입상' 같은 줄에서도 자동으로 찾으므로(analysis.crop_switches) 여기는 확인된 방만 적는다.
# 바꿀 땐 이 표를 고치거나 DATA_DIR\crop_switch.json ({"B08": "2026-11-24"}) 을 만든다 — 파일 쪽이 우선.
CROP_SWITCH = {"B01": "2026-11-16", "B02": "2026-11-17", "B03": "2026-11-18", "B04": "2026-11-19",
               "B05": "2026-11-20", "B06": "2026-11-21", "B07": "2026-11-23"}
CROP_SWITCH_FILE = os.path.join(DATA_DIR, "crop_switch.json")
# 새송이 마지막 입상일. 이 날 뒤로 새송이 일지에 적힌 '입상'은 모두 팽이로 본다 — 위 표에 없는 방도 자동으로 전환 방이 된다 (v1.42.0)
SS_LAST_STOCK = "2026-11-13"
# 새송이 화면 표시 — 2026-12 새송이 재배를 접어 앱 화면·보고서에서 새송이를 숨긴다 (v1.55.0, 학주님 "앱내에 새송이 관련 부분은 일단 없애자").
# 자료·판독 코드는 그대로 두므로 True 로 바꾸면 예전처럼 다시 보인다. 제2농장(연우 재배사) 팽이는 계속 보인다.
SHOW_SS = False
CROPS = ("팽이", "새송이") if SHOW_SS else ("팽이",)
# 재배 분석에서 빼는 방 (저온 보관실·미가동·재배 외 용도). 데이터 상태·이상 감시에는 포함
EXCLUDE_ROOMS = {"B10", "C01", "C02", "D09", "D10", "D11", "D12", "D13", "D14"}
# 이상 감시에서도 빼는 방 (재배와 무관한 용도)
# C01 = 권지 건조장(2026-12-21 학주님 확인 — 유니팜에는 '팽이'로 등록돼 있으나 덥고 건조하게 돌림: 12/21 35.6℃·습도 10.8%)
# C02 = 빈 방(창고·균긁기 통로, 2026-12-21 학주님 확인), D09 = 관리목록에서 빠진 방(유니팜 API에만 남아 있음)
MONITOR_EXCLUDE = {"C01", "C02", "D09"}
# 유니팜에 일부러 연결하지 않는 방 (2026-12-28 학주님: "D동전체와 A동 8~10번은 … 일부러 연결 안하고 있어").
# '연결 끊김'(이상 감시 로그 중단·카톡 기록 끊김·입상한 방 자료 없음)만 알리지 않는다. 다시 연결해 자료가 들어오면 센서 이상·장비 에러 등은 그대로 본다.
# 다시 연결한 뒤 끊김도 알림 받으려면 여기서 그 방을 뺀다.
UNLINKED_ROOMS = {f"D{i:02d}" for i in range(1, 15)} | {"A08", "A09", "A10"}
PAENGI_BALSIL_ROTATION = [f"발이실{i:02d}" for i in range(3, 19)]   # 1·2번은 다른 용도
# 액탱크: 배지 살균·냉각 후 플라스크 균 접종(탱크 접종)까지 달력 일수. 평소 1~2일, 주말 3일.
# 2026-10-05 병 접종분 약 1만 병 오염 — 그 탱크(11호 PF5/T-260928-1)는 추석 연휴로 9/23 살균 후 5일 뒤 접종(담당자 확인).
TANK_WAIT_WARN_DAYS = 4      # 이 일수 이상이면 경고 (연휴 등). 재살균하거나 병 접종 전 pH·현미경 확인
TANK_PH_LOW = 6.15           # 팽이 탱크 pH 가 이 값 이하이면 참고 표시 (2026년 팽이 탱크 하위 약 4%)
TANK_LINK_MAX_DAYS = 10      # 직전 액탱크 살균 사이클이 이보다 멀면 살균 기록 없음으로 봄 (살균솥 기록은 2026-03 부터)

# 팽이 QC 절대 판정선 — 품질 기준서(Z:\안석구\송곡리 팽이 포장실\QC\260619_QC_재구성.xlsx, 2026-06-19 서식 B)의
# 항목별 점수 앵커로 계산한 값. 가중치: 개체충실도 25 · 갓크기 20 · 갓상태 6 · 갓기형 5 · 갓병내균일 9 · 대길이 15 · 대병내균일 9 · 대병간균일 6 · 병해 5
#   모든 항목 '정상·양호' 앵커(개체 8 / 갓 8.5mm→8.2 / 상태·기형·병해 10 / 균일 9 / 대길이 9.5)  → 88.3
#   균일성 항목이 모두 '다소 편차'(8)                                                     → 85.1
#   '편차 큼'(7) + '키작은개체·개체수 부족'(7)                                             → 78.7
#   '심함' 수준(개체 6·갓 10mm·상태/기형 5·균일 6·대길이 7)                                → 55~60
# 서식 A(2026-06-18 이전, 가중치 20/20/15/15/10/10/10)는 앵커가 없어 절대 판정을 하지 않는다. 서식이 달라 점수도 서로 비교하지 않는다.
RAIN_MARK_MM = 3.0        # 배치 탐색기 습도 그래프에 "비 온 날" 동그라미를 찍는 최소 강수량(mm). 이슬비는 뺀다
QC_BANDS = {"B": [(85, "양호"), (79, "보통"), (0, "미흡")]}

SEASON = {12: "겨울", 1: "겨울", 2: "겨울", 3: "봄", 4: "봄", 5: "봄",
          6: "여름", 7: "여름", 8: "여름", 9: "가을", 10: "가을", 11: "가을"}

# 팽이 발이실 억제 하강 표준(1~6월 방식): 일차 → 설정온도
PAENGI_SUPPRESS_STD = {11: 14.5, 12: 11.0, 13: 5.5, 14: 4.0}

# 이상 감시 기준 — v1.22.0 에서 2026-01~10 실측 분포로 다시 정함 (주의가 너무 많아 산만하다는 의견 반영)
#   원칙: 정상 운전에서도 늘 생기는 값(습도 포화·냉각실 뜨거운 솥·입실 직후 온도)은 이상으로 보지 않고,
#         같은 방에서 며칠 이어지는 건 하루 한 줄이 아니라 '한 건(N일 연속)'으로 묶는다.
RULES = {
    # ── 환경(유니팜) ──
    "track_err_c": 2.0,        # 온도 추종오차 °C (1.5→2.0). 입실·입상 당일과 다음날, 냉각실·배양실을 뺀 운전일의 99.5% 가 이 안
    "track_skip_days": 1,      # 입실·입상(재배일자 리셋) 뒤 이 일수까지는 추종오차를 보지 않음 (병이 들어와 식는 중)
    "hum_sat_max": 115.0,      # 습도 101~115% 는 센서 포화(물기)로 보고 '센서 이상'에서 뺌 (넘은 날의 99% 가 114% 이하)
    "cool_room_temp_max": 80.0,  # 냉각실은 45℃ 넘는 뜨거운 솥이 매일 들어오므로 80℃까지는 정상 값
    "sensor_bad_min": 30,      # 센서 이상: 불가능한 값이 하루 이 분 이상
    "err_min": 120,            # 장비 에러: 에러 상태가 하루 이 분 이상 (60→120. 대부분 저온실 '안심한계값 초과' 경보)
    "log_stale_days": 2,
    "sensor_temp_max": 45.0,
    "sensor_temp_min": -5.0,
    # ── 배양 ──
    "scrape_bad_paengi": 0.8,  # 균긁기 불량률 % (주간) 0.5→0.8. 여름 아닌 때 주간 99% 가 0.82% 이하
    "scrape_bad_ss": 0.4,      # 0.3→0.4. 여름 아닌 때 최대 0.28%
    "scrape_high_mult": 2.5,   # 기준의 이 배 이상이면 '높음' (팽이 2.0%, 새송이 1.0%)
    "kwonji_bad": 1.0,         # 권지 불량률 % (주간) 0.5→1.0. 여름 아닌 때 주간 95% 가 0.63% 이하
    "inoc_loss": 0.2,
    "cult_temp_c": 2.0,        # 배양실 설정과 실측 차이 °C (1.0→2.0). 배양실2는 늘 1.3℃ 낮게 운전하므로 그보다 크게 벗어날 때만
    "cult_hum": 85,            # 배양실 습도 % (그대로)
    "cult_days": 3,            # 배양실 조건이 최근 며칠 이상일 때
    # ── 새송이 입상 ──
    "ss_bottles_tol": 0.20,    # 방당 병수가 같은 동(A~D) 최근 120일 중앙값에서 ±20% 넘게 벗어날 때 (예전 고정 범위 5,000~7,500병은
                               #   방이 작은 D동이 늘 걸려서 없앰). 비교할 입상이 8번 미만이면 판정 안 함
    "suppress_tol_c": 1.5,
    # ── 냉각실·살균 ──
    "cool_slow_ratio": 1.5,    # 냉각 느림: 평소(같은 방·같은 솥수) 소요시간의 이 배 (1.3→1.5)
    "cool_slow_add_min": 90,   #   이면서 평소보다 이 분 넘게 더 걸릴 때 (60→90). 사건의 약 2% 가 걸림
    "overcool_c": 3.0,         # 냉각실 과냉: 설정보다 이 ℃ 넘게 낮은 시간이
    "overcool_min": 60,        #   하루 이 분 이상 (30→60). 냉각실은 자체 시스템이 제어하고 uni-farm 센서는 모니터링용이라 '낮음'으로만 (v1.30.0)
    "overcool_alert": False,   # 냉각실 과냉을 공정 경고·배치 보고서에 낼지. 냉각실은 SYSNET 이 따로 제어해서 uni-farm 센서 기준 과냉은
                               #   자주 떠 헷갈림 → 끔 (v1.54.2, 학주님). SYSNET 을 연결하면 그 자료로 다시 켤 것
    # ── 접종 시 배지온도 (재배 관리자 종합관리 '접종온도', 솥 단위) — 2026년 실측: 중앙 14.5℃, 99% 가 12.1~15.8℃ (v1.30.0) ──
    "inoc_temp_low": 13.0,     # 이보다 낮으면 '중간' (과냉된 배지)
    "inoc_temp_high": 16.0,    # 이보다 높으면 '중간' (덜 식은 배지)
    "inoc_temp_low_hi": 12.0,  # 이보다 낮으면 '높음'
    "inoc_temp_high_hi": 17.0, # 이보다 높으면 '높음'
    "stocked_active_days": 45, # 새송이 재배사로 옮긴 팽이(전환 방): 입상 뒤 이 날수까지를 '입상해 키우는 중'으로 보고 유니팜 자료가 없으면 경고 (v1.46.0)
    "loads_stale_days": 6,     # 솥 단위 기록(재배관리·재배일보 종합관리)의 마지막 입병일이 이 날수보다 오래되면 '자료 끊김' — 접종 배지온도·살균 지연을 판정하지 못함 (v1.41.0)
    # ── 카톡 냉각기 가동률 급등 ──
    "surge_up": 0.20,          # 평소보다 가동률이 이만큼(20%p) 높고
    "surge_ratio": 1.5,        #   평소의 1.5배 이상인 날이 이틀 연속이거나
    "surge_spike": 0.35,       #   하루라도 35%p 넘게 높으면 알림 (아침의 47%→23%에만 뜸)
    # ── 배치 이력서 판정 (z = 평균에서 표준편차 몇 배) ──
    "z_warn": 1.5,             # 주의 (1.0→1.5)
    "z_bad": 2.0,              # 나쁨 (1.5→2.0)
    "z_diff": 2.0,             # 방향 없는 항목의 '평소와 다름' (1.5→2.0). '약간 다름'은 없앰
}

RAW_FIELDS = [
    "reg_date", "timestamp", "farm_code", "dong_code", "run_status", "plant", "run_mode",
    "growth_progress", "co2", "temp", "humidity", "illum",
    "s1_co2", "s1_temp", "s1_humidity", "s1_ilum", "s2_co2", "s2_temp", "s2_humidity", "s2_ilum",
    "s3_co2", "s3_temp", "s3_humidity", "s3_ilum", "s4_co2", "s4_temp", "s4_humidity", "s4_ilum",
    "co2_type", "co2_val", "co2_val2", "temp_type", "temp_val", "temp_val2",
    "humi_type", "humi_val", "humi_val2", "ilum_type", "ilum_val", "ilum_val2",
    "co2_relay", "heater_relay", "freezer_relay", "humidity_relay", "dehumidity_relay", "ilum_relay",
    "co2_error", "temp_error", "humi_error", "ilum_error", "vent_error", "heater_error", "freeze_error",
    "humidify_error", "dehumidify_error", "ilum_output_error", "sensor_error", "device_error",
    "sensor1_error", "sensor2_error", "sensor3_error", "sensor4_error",
]
ERR_FIELDS = ["co2_error", "temp_error", "humi_error", "sensor_error", "device_error",
              "sensor1_error", "sensor2_error", "sensor3_error", "sensor4_error"]


def room_name(farm, code):
    return ROOM.get(str(farm), {}).get(str(code).zfill(2), f"{farm}-{code}")


def ensure_dirs():
    os.makedirs(CACHE_DIR, exist_ok=True)


# ───────── 반가공센터 현황 (v1.21.0~) ─────────
# 업무자료 사본 폴더(copy_banagong.bat 이 \\jinsung\반가공\업무자료 → Downloads\반가공자료 로 복사) 후보 — 처음 있는 곳을 쓴다
BANAGONG_SRC = [os.path.join(HOME, "Downloads", "반가공자료")]
BANAGONG_CACHE = os.path.join(CACHE_DIR, "banagong")           # 화면용 JSON
# 카카오톡 팀 채팅방(연우/진성 관리자 업무방) 사진 — Claude 예약 작업이 톡클라우드에서 받아 두는 곳과 판독 결과 (v1.33.0)
TALK_DIR = os.path.join(DATA_DIR, "톡클라우드")
TALK_CACHE = os.path.join(CACHE_DIR, "talk")
BANAGONG_COPY_BAT = os.path.join(HOME, "Downloads", "copy_banagong.bat")


# ───────────── Streamlit 요소를 화면 폭에 맞추는 인자 (v1.60.0) ─────────────
# 새 Streamlit 은 width="stretch" 를 쓰고 use_container_width 는 없어질 예정이다(쓸 때마다 경고가 앱 기록에 찍혀 기록의 절반을 차지했다).
# kind "table"(dataframe·altair_chart·image)은 1.47 이상이면 새 인자. 그 밖(요소 이름 "button"·"form_submit_button"·"link_button"·"pyplot")은
# 그 함수에 width 인자가 있을 때만 새 인자를 쓰고 없으면 옛 인자를 쓴다 — Streamlit 버전이 달라도 화면이 깨지지 않게.
_ST_FULL = {}


def st_full(kind="table"):
    if kind in _ST_FULL:
        return _ST_FULL[kind]
    old, new = {"use_container_width": True}, {"width": "stretch"}
    try:
        import inspect
        import re as _re
        import streamlit as _st
        if kind == "table":
            out = new if tuple(int(x) for x in _re.findall(r"\d+", _st.__version__)[:2]) >= (1, 47) else old
        else:
            out = new if "width" in inspect.signature(getattr(_st, kind)).parameters else old
    except Exception:
        out = old
    _ST_FULL[kind] = out
    return out


# 같은 자료로 같은 밑계산을 되풀이하지 않기(analysis._memo). 문제가 생기면 False 로 끈다 (v1.60.0)
MEMO = True

