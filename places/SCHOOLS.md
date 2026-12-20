# 학교 배정 자료

초등학교는 단지 대표점 또는 확인한 단지 경계가 공식 통학구역에 포함되는지로 후보를 찾아요. 판정은 **추정**으로 표시하고 공동통학구역·여러 구역·경계 교차는 **확인 전/복수**로 남겨요. 대표점만 있으면 학구 경계 20m 이내도 확인 전으로 남겨요. 서로 다른 아파트 동의 대표점이 다른 통학구역에 속할 때는 **동에 따라 다름**을 표시해요. 단지 외곽이 경계에 닿는 것만으로 동별 배정이 다르다고 단정하지 않아요. 주소별 고시나 취학통지로 확인하기 전에는 확정으로 올리지 않아요.

중학교는 학교군·중학구에 연결된 학교 중 가까운 도보 경로를 찾아요. 성별·출신 초등학교·지원·추첨 조건까지 확인한 개별 배정은 아니므로 **학교군 후보 · 개별 배정 확인 전**으로 표시해요. 고등학교는 가까운 학교를 유지하면서 **배정 확인 전**으로 표시해요.

배정 후보나 도보 조회를 확인하지 못하면 기존 학교와 거리를 유지해요. 다른 학교의 배정 정보에 기존 학교의 거리를 붙이지 않아요. 횡단보도가 OSM에 없다는 결과도 실제 횡단보도가 없다는 뜻은 아니에요.

Overpass에서 횡단보도 길 정보를 받지 못하면 공식 OSM 노드 API에서 확인한 지점만 세고 일부 결과라고 기록해요. 지점 표시가 보이면 **표시 있음 · 일부 추정**, 보이지 않으면 **추가 확인 전**으로 표시해요. 노드만으로 실제 횡단보도 수를 단정하거나 표시가 없다는 이유로 횡단보도가 없다고 표시하지 않아요.

## 출처

한국교육시설안전원 [학구도 공공데이터](https://schoolzone.emac.kr/publicData/publicDataList.do)를 써요. 2026-09-20 통학구역·학교군 SHP와 학교-학구도 연계 CSV, 2026-10-01 학교 위치 CSV를 연결했어요. SHP의 `.prj`를 읽어 EPSG:5186인지 확인하고 경도·위도 순서로 변환해요. 일부 원본 폴리곤의 자기 교차는 GIS 도구로 복구하며 해당 구역 판정은 확인 전으로 남겨요.

- [초등학교 통학구역](https://www.data.go.kr/data/15159265/fileData.do)
- [중학교 학교군](https://www.data.go.kr/data/15159264/fileData.do)
- [고등학교 학교군](https://www.data.go.kr/data/15159263/fileData.do)
- [학교-학구도 연계정보](https://www.data.go.kr/data/15159266/fileData.do)
- [초중등학교 위치](https://www.data.go.kr/data/15159184/fileData.do)

공공데이터포털에서 무료·이용허락범위 제한 없음으로 공개하는 파일이며 API 키를 발급하지 않고 파일을 받아 써요. 원본 SHP·CSV·압축파일은 저장소에 넣지 않고 단지별 결과만 `neighborhood.json`에 넣어요. 학구도는 반기 자료라 이후 변경을 놓칠 수 있고 실제 배정은 관할 교육지원청에서 확인해야 해요.

## 갱신

GIS 처리는 별도 Python 환경에 `pyshp`, `pyproj`, `shapely`가 필요해요. 대시보드 실행과 배포에는 이 패키지가 필요하지 않아요.

도보 조회에서 macOS 내장 Python 3.9의 TLS 연결 오류가 나면 설치된 Homebrew Python(`/opt/homebrew/bin/python3`)을 써요. 인증서 검증을 끄거나 연결 보안 설정을 바꾸지 않아요. GIS 처리는 원본을 읽는 환경에서 따로 실행하고 도보 조회·적용에는 GIS 패키지가 필요하지 않아요.

```sh
# source/ 아래 elem/elem.*, mid/mid.*, high/high.*, loc/loc.csv, link/link.csv
python3 -m aptwatch.schoolzones /path/to/source --out /path/to/requests.json
# 확인한 단지 외곽이 있으면 --footprints /path/to/footprints.json 추가
# footprints.json: 단지 ID를 키로 하는 WGS84 GeoJSON Polygon/MultiPolygon
# 각 도형의 building_points에 아파트 동 대표점 [경도, 위도] 배열을 넣으면 동별 분할도 점검해요.
python3 -m aptwatch.schoolroutes /path/to/requests.json --out /path/to/routes.json
python3 -m aptwatch.schoolroutes /path/to/requests.json --out /path/to/routes.json --apply
```

두 번째 명령은 기존 공개 OSRM·Overpass 조회를 쓰며 한 단지의 학교급마다 결과를 저장해요. 세 번째 명령은 네트워크 없이 적용하고 요청 파일이 바뀌었거나 출발·도착 좌표가 다르면 새 경로를 적용하지 않아요. 요청·경로 파일은 임시 폴더에 보관해요. `python3 -m aptwatch.places <단지 ID>`로 다시 만들 때도 기존 학구 후보와 학원 수를 유지해요.

## 도보 출발점과 학교 좌표 (2026-12-21)

학교 좌표는 위 초중등학교 위치 CSV 한 곳에서만 가져와요. OSM에서 찾은 가까운 학교도 이름(서울 접두 포함)이나 300m 안의 같은 급 학교로 맞춰서, 같은 학교는 어느 칸에서든 같은 점과 같은 도보 경로를 써요. 기존 가까운 고등학교 칸에는 특성화고·특목고를 두지 않고 가장 가까운 일반고·자공고 후보를 넣어요.

도보 경로는 단지 대표점 대신 단지 외곽(OSM) 중 학교와 가장 가까운 지점에서 출발해요. OSM 외곽에는 출입구 지점이 없어서 이 지점을 가장 가까운 출입구로 대신 써요. 외곽에서 1.5km 넘게 떨어진 학교는 출발점 차이가 전체 거리에 비해 작아서 단지 대표점 경로를 그대로 둬요. 학교가 외곽에 붙어 있어 TMAP이 몇 미터만 내주거나 너무 가깝다고 거절하면 **단지 바로 옆**과 직선거리만 적고 횡단보도 수는 적지 않아요.

```sh
python3 -m aptwatch.route_points /path/to/loc.csv --footprints _preview/footprints.json --plan  # 새 호출 수만 세기
python3 -m aptwatch.route_points /path/to/loc.csv --footprints _preview/footprints.json         # 바뀐 경로만 TMAP 호출(최대 80회)
```

출발점이나 학교 점이 30m 넘게 바뀐 경로만 다시 불러요. `school_types`로 성별 후보를 다시 고르면 그 뒤에 이 명령을 한 번 더 돌려요.
