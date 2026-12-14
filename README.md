# apt-watcher: 아파트 실거래가 수집기

국토교통부 실거래가 API로 송파구·강동구 아파트 매매를 매일 받아 SQLite에 쌓습니다. 받은 데이터로 관심 평형의 중앙값, 가격선 알림, 웹 대시보드를 만듭니다. 파이썬 표준 라이브러리만 쓰므로 설치할 패키지가 없습니다 (Python 3.9 이상).

## 하는 일

- 최근 3개월을 매일 다시 받습니다. 신고는 계약 후 최대 30일까지 늦게 들어오고, 해제도 나중에 표시되기 때문입니다.
- 새로 나타난 거래에는 처음 본 날짜(`first_seen`)를 남깁니다. 이 날짜가 신고 시점의 근사치입니다. 첫 수집으로 들어온 과거 거래는 `first_seen_is_backfill=1`로 따로 표시합니다.
- 해제로 바뀐 거래는 지우지 않고 `is_cancelled=1`과 처음 확인한 날(`cancel_seen`)을 남깁니다.
- 응답에서 사라진 거래(정정·삭제)도 지우지 않고 `removed_at`만 기록합니다. 응답이 불완전하면 사라짐 판정을 하지 않습니다.
- 원본 XML은 압축해서 `raw_payload`에 보관합니다. 나중에 지표 정의를 바꿔도 다시 계산할 수 있습니다.
- 보고서는 해제·직거래를 뺀 90일·180일 중앙값, 오늘 새로 신고된 거래, 가격선 이하 거래 알림, 구별 월간 거래량을 보여줍니다.

## 설치 (Mac mini)

1. data.go.kr에 로그인한 뒤 **국토교통부_아파트 매매 실거래가 상세 자료**에 활용 신청을 합니다. 마이페이지에서 일반 인증키(Decoding)를 복사합니다. Encoding 키를 넣어도 됩니다.
2. 이 폴더를 홈 폴더 바로 아래(예: `~/aptwatch`)에 둡니다. `~/Documents`나 `~/Desktop` 안에 두면 macOS 권한 때문에 launchd 실행이 막힐 수 있습니다.
3. 키와 설정을 만듭니다.
   ```bash
   cd ~/aptwatch
   echo 'MOLIT_SERVICE_KEY=여기에_키' > .env
   chmod 600 .env
   cp config.example.json config.json
   ```
4. API 응답을 확인합니다. 필드 목록이 나오면 키가 정상입니다.
   ```bash
   python3 -m aptwatch probe --lawd 11740 --ym 202611
   ```
   키를 막 발급받았다면 활성화까지 시간이 걸려 처음에는 `SERVICE_KEY_IS_NOT_REGISTERED` 오류가 날 수 있습니다.
5. 과거 2년치를 한 번 받습니다. 구 2개 × 24개월이라 48번 호출합니다.
   ```bash
   python3 -m aptwatch collect --months 24
   ```
6. 단지명을 확인합니다. 실거래 데이터의 단지명이 일반적으로 부르는 이름과 다를 수 있습니다.
   ```bash
   python3 -m aptwatch names --lawd 11740 --like 포레온
   python3 -m aptwatch names --lawd 11710 --like 아이파크
   ```
   나온 이름을 `config.json`의 `apt_names`에 그대로 넣습니다. 이름이 바뀌어도 단지를 확실하게 잡고 싶으면 `seq=` 값을 `apt_seqs`에 넣습니다.
7. 보고서를 확인합니다.
   ```bash
   python3 -m aptwatch report
   ```
8. 매일 07:40에 자동으로 실행되게 등록합니다.
   ```bash
   sed "s#__APTWATCH_DIR__#$HOME/aptwatch#" launchd/com.aptwatch.daily.plist > ~/Library/LaunchAgents/com.aptwatch.daily.plist
   launchctl load ~/Library/LaunchAgents/com.aptwatch.daily.plist
   launchctl start com.aptwatch.daily      # 바로 한 번 실행해서 확인
   tail -n 50 data/logs/daily.log
   ```
   LaunchAgent는 로그인한 사용자 세션에서 돌아갑니다. Mac mini가 자동 로그인 상태이고 잠자기가 꺼져 있어야 합니다.

## 대시보드

Mac mini가 직접 띄우는 웹 페이지입니다. GitHub Pages에 올리지 않는 이유는 데이터가 Mac mini의 SQLite에만 있고, 관심 단지·가격선 같은 개인 정보를 밖에 둘 필요가 없어서입니다.

화면 구성:
- 수집 상태와 가격선 알림
- 관심 평형별 카드: 90일 중앙값, 직전 90일 대비 변화율, 가장 가까운 가격선까지 남은 금액, 표본 부족 표시
- 선택한 평형의 거래 산점도: 중개·직거래·해제를 모양으로 구분하고, 3개월 이동 중앙값과 가격선을 함께 표시. 최근 30일은 신고 진행 중 구간으로 음영 처리
- 평형별 3개월 이동 중앙값 비교
- 구별 월간 거래량 (최근 두 달은 집계 중으로 연하게 표시)
- 차트마다 표 보기, 6·12·24개월 기간 전환, 밝게·어둡게 테마

띄우는 방법은 두 가지입니다.

```bash
python3 -m aptwatch serve              # http://localhost:8765
python3 -m aptwatch export             # data/dashboard.html 한 파일 (서버 없이 열기)
```

`daily`도 실행할 때마다 `data/dashboard.html`을 새로 만듭니다.

서버를 항상 켜 두려면:
```bash
sed "s#__APTWATCH_DIR__#$HOME/aptwatch#" launchd/com.aptwatch.web.plist > ~/Library/LaunchAgents/com.aptwatch.web.plist
launchctl load ~/Library/LaunchAgents/com.aptwatch.web.plist
```
기본은 Mac mini 자신만 접속할 수 있습니다(127.0.0.1). 휴대폰이나 다른 기기에서 보려면 plist의 `127.0.0.1`을 `0.0.0.0`으로 바꾸세요. 그러면 같은 네트워크의 누구나 볼 수 있으므로, 집 밖에서 볼 때는 포트를 공유기에 열지 말고 Tailscale 같은 VPN으로 접속하는 것을 권합니다.

## 명령

| 명령 | 하는 일 |
| --- | --- |
| `collect [--months N] [--ym 202501 ...]` | 실거래가 수집. 기본은 `refresh_months`(3개월) |
| `report [--notify]` | 관심 평형 요약. `data/reports/날짜.md`에도 저장 |
| `daily [--notify]` | collect, report, export를 한 번에 (launchd용) |
| `serve [--host] [--port]` | 대시보드 웹 서버 (기본 127.0.0.1:8765) |
| `export [--out 파일]` | 데이터를 담은 대시보드 HTML 한 파일 |
| `names --lawd 11740 [--like 이름]` | DB에 있는 단지명·단지일련번호 찾기 |
| `probe --lawd 11740 --ym 202611` | API 응답 필드를 그대로 출력 |

## 설정 (`config.json`)

- `districts`: 수집할 시군구 코드. 송파구 11710, 강동구 11740.
- `watch`: 관심 평형. `area_min`, `area_max`는 전용면적(㎡) 범위입니다. 84㎡ 타입은 실제로 84.xx로 신고됩니다.
- `lines_manwon`: 평형별 가격선(만원). 25억 = 250000. 이 값 이하의 실거래(해제·직거래 제외)가 새로 신고되면 알림을 띄웁니다. 첫 수집으로 들어온 과거 거래로는 알림을 띄우지 않습니다.
- `min_trades`: 90일 유효 거래가 이보다 적으면 표본 부족으로 표시합니다.

## 한계

- 올림픽파크포레온처럼 입주한 지 얼마 안 된 단지는, 그 이전 거래가 분양권·입주권 API에 따로 있습니다. 이 수집기는 아파트 매매만 받습니다.
- 동 정보는 등기가 끝난 거래만 공개됩니다.
- API에 거래 고유 ID가 없습니다. 그래서 단지·면적·층·계약일·금액이 모두 같은 거래는 순번으로만 구분합니다.

## 테스트

```bash
python3 -m unittest discover -s tests -t .
```
