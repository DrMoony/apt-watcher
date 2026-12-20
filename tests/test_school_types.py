from unittest import TestCase

from aptwatch import school_types as st


def neis(name, coedu="남여공학", hs=None, fond="공립", line=None, office="B10"):
    kind = "중학교" if name.endswith("중학교") else "고등학교"
    return {"SCHUL_NM": name, "SCHUL_KND_SC_NM": kind, "COEDU_SC_NM": coedu, "HS_SC_NM": hs,
            "FOND_SC_NM": fond, "SPCLY_PURPS_HS_ORD_NM": line, "ATPT_OFCDC_SC_CODE": office}


def loc(sid, name, lat, lon, office="B10", address="서울특별시 송파구 어딘가"):
    return {"id": sid, "name": name, "office": office, "lat": lat, "lon": lon, "address": address}


class SchoolTypeTest(TestCase):
    def test_classify_gender_and_high_school_type(self):
        self.assertEqual(st.classify(neis("배재고등학교", "남", "자율고", "사립")), {"gender": "남", "type": "자사고"})
        self.assertEqual(st.classify(neis("경일고등학교", hs="자율고")), {"gender": "공학", "type": "자공고"})
        self.assertEqual(st.classify(neis("한영외국어고등학교", hs="특목고", fond="사립", line="외국어계열")),
                         {"gender": "공학", "type": "특목고", "sub": "외고"})
        self.assertEqual(st.classify(neis("서울예술고등학교", hs="특목고", line="예술계열"))["sub"], "예고")
        self.assertEqual(st.classify(neis("잠실여자고등학교", "여", "일반고")), {"gender": "여", "type": "일반고"})
        self.assertEqual(st.classify(neis("대원국제중학교")), {"gender": "공학", "type": "국제중"})
        self.assertEqual(st.classify(neis("오륜중학교")), {"gender": "공학", "type": "일반중"})

    def directory(self):
        rows = [neis("가락고등학교", hs="일반고"), neis("잠실여자고등학교", "여", "일반고"),
                neis("배명고등학교", "남", "일반고", "사립"), neis("중동고등학교", "남", "자율고", "사립"),
                neis("현대고등학교", hs="자율고", fond="사립"),
                neis("한영외국어고등학교", hs="특목고", fond="사립", line="외국어계열"),
                neis("서울예술고등학교", hs="특목고", line="예술계열"),
                neis("같은고등학교", hs="일반고"), neis("같은고등학교", hs="특성화고"),
                neis("미사고등학교", hs="일반고", office="J10"), neis("미사여자고등학교", "여", "특성화고", office="J10")]
        locs = {"g": loc("g", "가락고등학교", 37.500, 127.110), "j": loc("j", "잠실여자고등학교", 37.501, 127.100),
                "b": loc("b", "배명고등학교", 37.490, 127.100), "c": loc("c", "중동고등학교", 37.49, 127.08),
                "h": loc("h", "현대고등학교", 37.52, 127.03), "s": loc("s", "한영외국어고등학교", 37.53, 127.14),
                "a": loc("a", "서울예술고등학교", 37.4975, 127.1075), "x": loc("x", "같은고등학교", 37.5, 127.0),
                "m": loc("m", "미사고등학교", 37.565, 127.19, "J10", "경기도 하남시 미사대로 1"),
                "w": loc("w", "미사여자고등학교", 37.566, 127.19, "J10", "경기도 하남시 미사대로 2")}
        return st.directory(rows, locs)

    def test_directory_skips_ambiguous_names(self):
        d = self.directory()
        self.assertNotIn(("B10", "같은고등학교"), d["tags"])
        self.assertEqual({s["id"] for s in d["schools"]}, set("gjbchsamw"))

    def test_plan_picks_by_gender_from_general_pool_only(self):
        start = (37.4974, 127.1074)
        cand = lambda sid, name, lat, lon, air: {"id": sid, "name": name, "lat": lat, "lon": lon, "air": air}
        data = {"complexes": {
            "helio": {"lat": start[0], "lon": start[1], "schools": {
                "high": {"name": "서울예술고등학교", "lat": 37.4975, "lon": 127.1075, "basis": "nearest"}},
                "school_zones": {"high": {"candidates": [
                    cand("b", "배명고등학교", 37.49, 127.10, 300), cand("c", "중동고등학교", 37.49, 127.08, 200),
                    cand("j", "잠실여자고등학교", 37.501, 127.10, 700), cand("g", "가락고등학교", 37.5, 127.11, 900),
                    cand("q", "모르는고등학교", 37.5, 127.1, 10)]}}},
            "misa-paragon": {"lat": 37.564, "lon": 127.193, "schools": {}, "school_zones": {"high": {"candidates": []}}}}}
        out = st.plan(data, self.directory())
        helio = out["data"]["complexes"]["helio"]
        picks = helio["gender_schools"]["high"]
        self.assertEqual((picks["son"]["name"], picks["daughter"]["name"]), ("배명고등학교", "잠실여자고등학교"))
        self.assertEqual(helio["schools"]["high"]["type"], "특목고")
        self.assertEqual(helio["school_zones"]["high"]["candidates"][1]["type"], "자사고")
        self.assertIn("모르는고등학교", out["untagged"])
        self.assertEqual(helio["apply_schools"]["jasa"]["son"]["name"], "중동고등학교")
        self.assertEqual(helio["apply_schools"]["jasa"]["daughter"]["name"], "현대고등학교")
        self.assertEqual(helio["apply_schools"]["special"]["son"]["name"], "한영외국어고등학교")  # 예고 제외
        misa = out["data"]["complexes"]["misa-paragon"]["gender_schools"]["high"]
        self.assertEqual({p["name"] for p in misa.values()}, {"미사고등학교"})  # 특성화고 제외, 같은 시만
        self.assertEqual(misa["son"]["basis"], "nearby")

    def test_routed_zone_school_is_kept_when_gender_fits(self):
        data = {"complexes": {"helio": {"lat": 37.4974, "lon": 127.1074, "schools": {
            "high": {"id": "g", "name": "가락고등학교", "lat": 37.5, "lon": 127.11, "basis": "zone_candidate"}},
            "school_zones": {"high": {"candidates": [
                {"id": "b", "name": "배명고등학교", "lat": 37.49, "lon": 127.1, "air": 300},
                {"id": "g", "name": "가락고등학교", "lat": 37.5, "lon": 127.11, "air": 900}]}}}}}
        picks = st.plan(data, self.directory())["data"]["complexes"]["helio"]["gender_schools"]["high"]
        self.assertEqual((picks["son"]["id"], picks["daughter"]["id"]), ("g", "g"))

    def test_routes_reuse_existing_walks_and_skip_far_apply_schools(self):
        tmap = {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 500, "min": 7, "date": "2026-12-20"}
        near = {"id": "g", "name": "가락고등학교", "lat": 37.5, "lon": 127.11, "air": 400}
        other = {"id": "j", "name": "잠실여자고등학교", "lat": 37.501, "lon": 127.1, "air": 700}
        far = {"id": "h", "name": "현대고등학교", "lat": 37.52, "lon": 127.03, "air": 8000, "type": "자사고"}
        data = {"complexes": {"helio": {"lat": 37.4974, "lon": 127.1074,
                                        "schools": {"high": {**near, "tmap": tmap}},
                                        "gender_schools": {"high": {"son": near, "daughter": other}},
                                        "apply_schools": {"jasa": {"son": far, "daughter": far}}}}}
        needs = st.route_needs(data, {})
        self.assertEqual([n["key"] for n in needs], ["helio|j"])
        with self.assertRaises(ValueError):
            st.fetch_walks(needs, {}, max_calls=0)
        start = [37.4974, 127.1074]
        cache = {"helio|j": {"start": start, "end": [37.501, 127.1], "date": "2026-12-20",
                             "tmap": {"crosswalk": 2, "footbridge": 0, "underpass": 0, "m": 975, "min": 13}}}
        self.assertEqual(st.route_needs(data, cache), [])
        out = st.attach_walks(data, cache)["complexes"]["helio"]
        self.assertEqual(out["gender_schools"]["high"]["son"]["tmap"], tmap)
        self.assertEqual(out["gender_schools"]["high"]["daughter"]["tmap"]["m"], 975)
        self.assertNotIn("tmap", out["apply_schools"]["jasa"]["son"])
