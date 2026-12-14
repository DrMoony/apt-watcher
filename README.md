# apt-watcher: 아파트 실거래가 수집기

국토교통부 실거래가 API로 송파구·강동구 아파트 매매를 매일 받아 SQLite에 쌓습니다. 받은 데이터로 관심 평형의 중앙값, 가격선 알림, 웹 대시보드를 만듭니다. 파이썬 표준 라이브러리만 쓰므로 설치할 패키지가 없습니다 (Python 3.9 이상).

## 하는 일

- 최근 3개월을 매일 다시 받습니다. 신고는 계약 후 최대 30일까지 늦게 들어오고, 해제도 나중에 표시되기 때문입니다.
- 새로 나타난 거래에는 처음 본 날짜(`first_seen`)를 남깁니다. 이 날짜가 신고 시점의 근사치입니다. 첫 수집으로 들어온 과거 거래는 `first_seen_is_backfill=1`로 따로 표시합니다.
- 해제로 바뀐 거래는 지우지 않고 `is_cancelled=1`과 처음 확인한 날(`cancel_seen`)을 남깁니다.
- 응답에서 사라진 거래(정정·삭제)도 지우지 않고 `removed_at`만 기록합니다. 응답이 불완전하면 사라짐 판정을 하지 않습니다.
- 원본 XML은 압축해서 `raw_payload`에 보관합니다. 나중에 지표 정의를 바꿔도 다시 계산할 수 있습니다.
- 보고서는 해제·직거래·중복 의심을 뺀 90일·180일 중앙값, 오늘 새로 신고된 거래, 가격선 알림, 시군구별 월간 거래량을 보여줍니다.

### 중복 의심 거래

같은 세대가 두 번 잡혔을 가능성이 높은 거래는 중앙값과 알림에서 뺍니다. 지우지는 않고 대시보드에 점선 원으로 표시합니다.

| 조건 | 판정 |
| --- | --- |
| 동 정보가 둘 다 있고, 같은 동·같은 층, 90일 이내 | 중복 의심 |
| 동 정보가 없고, 같은 층·같은 면적, 금액 차이 1% 이내, 30일 이내 | 중복 의심 |
| 동 정보가 없고 층만 같음 | 별개 거래로 둠 |

동 정보는 등기가 끝난 거래만 공개되므로 최근 거래는 대부분 동이 비어 있습니다. 대단지는 같은 층이 수십 세대라서, 층만으로 지우면 진짜 거래가 빠집니다. 둘 중 먼저 계약된 쪽을 의심 거래로 표시합니다. 나중 것이 정정·재신고본일 가능성이 높기 때문입니다.

### 가격선 알림

가격선(기본 25억·15억) 이하 거래가 새로 신고되면 알립니다. 단, 그 평형의 **직전 180일 중앙값이 가격선보다 위였을 때만** 알립니다. 원래 17억대에 거래되는 단지에서 "25억 이하" 알림이 뜨는 것을 막기 위해서입니다. macOS 알림과 대시보드 알림 상자는 즐겨찾기 단지만 보여줍니다.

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
- 수집 상태와 가격선 알림 (즐겨찾기 단지)
- 필터 한 줄: 기간(6·12·24개월), 지역(고덕·올림픽공원·잠실·미사), 평형(84·59), 즐겨찾기만
- 지역별 단지 카드: 84㎡·59㎡ 각각의 90일 중앙값, 직전 90일 대비 변화율, 가장 가까운 가격선까지 남은 금액, 표본 부족 표시, 즐겨찾기 별
- 선택한 평형의 거래 산점도: 중개·직거래·중복 의심·해제를 모양으로 구분하고, 3개월 이동 중앙값과 가격선을 함께 표시. 최근 30일은 신고 진행 중 구간으로 음영 처리. 점에 마우스를 올리면 동·층·신고 확인일이 보입니다.
- 같은 지역·같은 평형 단지끼리 3개월 이동 중앙값 비교
- 시군구별 월간 거래량 (최근 두 달은 집계 중으로 연하게 표시)
- 차트마다 표 보기, 밝게·어둡게 테마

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
### 밖에서 보기 (Tailscale)

서버는 Mac mini 자신만 접속할 수 있게(127.0.0.1) 그대로 두고, Tailscale이 본인 기기에만 HTTPS로 열어 주는 방식을 권합니다. 공유기 포트를 열지 않아도 되고, 같은 Tailscale 계정에 로그인한 기기 말고는 접속할 수 없습니다.

1. Mac mini와 휴대폰에 Tailscale 앱을 설치하고 같은 계정으로 로그인합니다.
2. Mac mini 터미널에서 대시보드를 Tailscale에 연결합니다.
   ```bash
   tailscale serve --bg 8765
   tailscale serve status      # 접속 주소 확인 (https://<맥미니이름>.<tailnet>.ts.net)
   ```
3. 휴대폰에서 Tailscale을 켠 채로 그 주소를 엽니다. 홈 화면에 추가해 두면 앱처럼 쓸 수 있습니다.

주의: `tailscale funnel`은 인터넷 전체에 공개하는 명령입니다. 이 대시보드에는 로그인이 없으므로 쓰지 마세요.

### Mac mini 없이 웹 주소로 보기 (GitHub Actions + Pages)

`.github/workflows/pages.yml`이 매일 07:40(한국시간)에 GitHub 서버에서 수집하고, 대시보드를 `https://drmoony.github.io/apt-watcher/`에 올립니다.

처음 한 번만 저장소 Settings에서:

1. **Secrets and variables → Actions → New repository secret**: 이름 `MOLIT_SERVICE_KEY`, 값은 data.go.kr 인증키
2. **Pages → Build and deployment → Source**: `GitHub Actions`
3. **Actions → daily-pages → Run workflow**로 첫 실행 (24개월 수집, 몇 분 걸림)

- DB는 `data` 브랜치에 gzip 한 파일로 최신본만 보관합니다. 원본 응답은 60일만 남깁니다.
- 설정은 저장소에 `config.json`이 있으면 그것을, 없으면 `config.example.json`을 씁니다.
- **주의**: Pages 주소는 로그인 없이 누구나 열 수 있습니다. 검색엔진 수집은 막아 뒀지만(noindex, robots.txt) 주소를 아는 사람은 관심 단지와 가격선을 볼 수 있습니다. 비공개 저장소에서 Pages를 쓰려면 GitHub 유료 플랜(Pro)이 필요합니다.
- 이 페이지에서 찍은 즐겨찾기는 그 기기 브라우저에만 저장됩니다.
- 코드만 바꿔 올린 경우(push)는 수집 없이 화면만 다시 만듭니다. 수집은 매일 아침과 수동 실행 때만 합니다.

**2018년부터 과거 거래 받기 (한 번만)**

**Actions → daily-pages → Run workflow**를 누르면 나오는 칸 중 `backfill_from`에 `201801`을 적고 실행합니다. 최근 24개월 이전 구간을 거래별 원문 없이 가볍게 받습니다(10~40분). 끝나면 단지 차트의 기간에 `2018~`이 생깁니다. 2018~2021년 11월 거래는 직거래 구분과 등기일이 없어 "등기 정보 없음"으로 표시됩니다(국토부가 그 뒤에 추가한 항목).

### 호가 기록 (크롬 익스텐션, PC)

네이버 부동산 단지 페이지를 열어 둔 상태에서 익스텐션 버튼을 누르면, **그 페이지가 이미 받은 매물 목록**을 읽어 **비공개 저장소 `apt-watcher-asks`** 의 `asks/` 폴더에 저장합니다. 이 공개 저장소에는 매물 데이터를 올리지 않습니다. 네이버에 따로 요청을 보내거나 페이지를 자동으로 넘기지 않고, 중개사 이름·연락처는 저장하지 않습니다. 저장하면 익스텐션이 이 저장소의 Actions에 화면 다시 만들기를 요청해, 1~2분 뒤 대시보드에 최저호가가 나옵니다. 대시보드(공개)에는 날짜별 최저·중앙 호가와 매물 수만 나옵니다.

**설치 (한 번만)**

1. 이 저장소 첫 화면에서 초록 **Code → Download ZIP**, 압축을 풉니다.
2. 크롬 주소창에 `chrome://extensions` → 오른쪽 위 **개발자 모드** 켜기 → **압축해제된 확장 프로그램을 로드** → 압축 푼 폴더 안의 `extension` 폴더 선택.
3. 주소창 오른쪽 퍼즐 아이콘에서 **실거래 감시 · 호가 기록** 옆 핀을 눌러 고정합니다.

**GitHub 토큰 만들기 (한 번만)**

1. GitHub 오른쪽 위 프로필 → **Settings** → 왼쪽 맨 아래 **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. Token name: `apt-watcher 호가`, Expiration: 1년.
3. Repository access: **Only select repositories** → `apt-watcher-asks`와 `apt-watcher` 두 개.
4. Permissions → Repository permissions → **Contents: Read and write**, **Actions: Read and write** 두 개.
5. **Generate token** → 나온 `github_pat_...`를 복사 (다시 볼 수 없음).
6. 익스텐션 아이콘 오른쪽 클릭 → **옵션** → 토큰 붙여넣기 → 저장. 호가 기록 저장소는 `DrMoony/apt-watcher-asks`, 대시보드 저장소는 `DrMoony/apt-watcher`로 기본 입력돼 있습니다.
7. 같은 토큰을 `apt-watcher` 저장소 **Settings → Secrets and variables → Actions → New repository secret**에 이름 `ASKS_TOKEN`으로 넣습니다. Actions가 이 토큰으로 비공개 호가 기록을 읽습니다. 없으면 대시보드에 호가가 나오지 않습니다.

예전 버전(0.1) 익스텐션을 쓰셨다면, `chrome://extensions`에서 **새로고침**(↻)을 눌러 0.2로 바꾸세요. 0.2는 공개 저장소에 저장하려 하면 거부합니다.

**쓰는 법**

1. new.land.naver.com에서 단지를 열고, 매물 목록에서 **매매**만 보이게 한 뒤 목록을 끝까지 내립니다.
2. 익스텐션 버튼 → 평형별 최저호가와 매물 수 확인 → **저장**.
3. 즐겨찾기 단지마다, 주 1~2회.

대시보드는 호가의 **하위 25%** 가격을 대표값으로 씁니다(매물 4건 이상일 때). 최저호가는 미끼 매물·1층·세입자 낀 매물에 끌려가서 시세 판단에 쓰기 어렵기 때문입니다. 단지를 펼치면 최근 기록의 **호가 분포**(막대 = 가격대별 매물 수, 곡선 = 분포 모양)가 나오고, 4주 이상 앞선 기록의 곡선을 점선으로 겹쳐 분포가 어느 쪽으로 움직였는지 보여줍니다. 하위25%·호가 중앙·실거래 90일 중앙·KB 매물 평균·KB 일반가를 세로선으로 함께 그립니다. 공개 페이지에는 이 두 기록의 가격 목록만 실리고(매물번호·동·층 없음), 나머지는 날짜별 요약값만 실립니다.

처음 몇 번은 "응답 표본도 저장"을 켜 두세요. 네이버 응답 형식이 예상과 다르면 그 표본을 보고 해석기를 고칩니다. 네이버 단지 이름이 관심 단지 이름과 다르면 비교 탭의 "연결되지 않은 호가 기록"에 나오고, `config.example.json`의 해당 단지에 `"naver_ids": ["단지번호"]`를 넣으면 연결됩니다.

### 즐겨찾기

카드의 별을 누르면 Mac mini DB에 저장되어 어느 기기에서 보든 같게 보입니다. 즐겨찾기한 단지는 지역 안에서 맨 앞에 오고, '즐겨찾기만' 버튼으로 걸러 볼 수 있으며, 가격선 알림도 즐겨찾기 단지만 띄웁니다. `export`로 만든 HTML 파일과 GitHub Pages에서는 즐겨찾기가 그 기기 브라우저에만 저장됩니다.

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

- `districts`: 수집할 시군구 코드. 송파구 11710, 강동구 11740, 하남시 41450.
- `complexes`: 관심 단지. 단지마다 84㎡(전용 83.5–86)와 59㎡(58.5–61) 두 평형을 자동으로 만듭니다. 한 평형만 보려면 `"types": ["84"]`를 넣습니다.
  - `region`: 대시보드에서 묶어 보여줄 지역 이름
  - `apt_names`: 실거래 데이터에 적힌 단지명. 띄어쓰기·가운뎃점 차이는 무시합니다. 비워 두면 '단지명 미확정'으로 표시됩니다.
  - `apt_seqs`: 단지일련번호(`names` 명령의 `seq=`). 이름이 바뀌어도 단지를 확실하게 잡습니다.
  - `kb_id`: KB부동산 단지 번호(KB 웹 주소의 단지기본일련번호). 있으면 단지를 펼칠 때 KB 시세를 보여줍니다.
- `lines_manwon`: 가격선(만원). 25억 = 250000.
- `min_trades`: 90일 유효 거래가 이보다 적으면 표본 부족으로 표시합니다.

예시 설정의 단지명은 실거래 데이터로 확인해 넣었습니다. 실거래 데이터의 이름은 흔히 부르는 이름과 다를 수 있습니다(예: 고덕래미안힐스테이트 → `래미안힐스테이트고덕`, 올림픽선수촌 → `올림픽선수기자촌1단지`·`2단지`·`3단지`). 단지를 추가할 때는 아래처럼 찾아서 `apt_names`에 넣으세요.

```bash
python3 -m aptwatch names --lawd 11740 --like 래미안
```

84·59㎡가 없는 단지는 `areas`로 평형 구간을 따로 정합니다. 예: `"areas": {"84": {"min": 102, "max": 104, "label": "103㎡"}}`. 키 `84`는 주력 평형, `59`는 소형 평형 자리입니다.

## KB 시세

단지를 펼치면 브라우저가 KB부동산(`api.kbland.kr`)에서 그 평형의 KB 일반가·하한가·상한가와 KB 매물 호가 평균·매물 수를 바로 받아 보여줍니다.

- **서버에는 저장하지 않습니다.** 서버나 Actions가 KB를 수집하지 않고, 저장소에도 KB 값을 넣지 않습니다. KB 이용약관(제14조 무단 정보 수집, 제12조 복제·배포)을 피하려고 펼칠 때 보는 사람의 브라우저가 조회하는 방식만 씁니다.
- **추이는 이 기기에만 쌓입니다.** 펼칠 때 받은 KB 일반가·하한·상한·매물 호가 평균을 그날 날짜로 브라우저(localStorage)에 남기고, 차트에 회색 띠(하한~상한)·점선(일반가)·네모(매물 호가 평균)로 그립니다. 단지를 펼친 날만 기록되고, 휴대폰과 PC 기록은 따로이며, 브라우저 데이터를 지우면 사라집니다.
- **비공식 주소입니다.** KB 웹이 내부적으로 쓰는 주소라 형식이 예고 없이 바뀌거나, KB가 다른 사이트에서 오는 요청을 막으면 "KB 시세를 받지 못했습니다"가 뜹니다.
- 평형 구간에 KB 타입이 여러 개면 세대수가 가장 많은 타입을 씁니다.
- 잠실래미안아이파크는 KB 단지 번호를 찾지 못해 비워 뒀습니다.

## 한계

- 올림픽파크포레온처럼 입주한 지 얼마 안 된 단지는, 그 이전 거래가 분양권·입주권 API에 따로 있습니다. 이 수집기는 아파트 매매만 받습니다.
- 동 정보는 등기가 끝난 거래만 공개됩니다.
- API에 거래 고유 ID가 없습니다. 그래서 단지·면적·층·계약일·금액이 모두 같은 거래는 순번으로만 구분합니다.

## 테스트

```bash
python3 -m unittest discover -s tests -t .
```
