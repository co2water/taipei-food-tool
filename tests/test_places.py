"""門牌座標與「推薦的店補上地圖」。全部離線，地址與店名是虛構的。"""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pipeline import doors, places, recommend

D = "大安區"
HEAD = "省市縣市代碼,鄉鎮市區代碼,村里,鄰,街路段,地區,巷,弄,號,橫座標,縱座標\n"
XY = (304300.0, 2769700.0)  # 大安區內


def post(n, title, author=None, **extra):
    return {"title": title, "url": f"https://a.example/{n}", "date": f"2026-11-{n:02d}", "source": author or f"部落格{n}",
            "district": D, "city": "台北市", **extra}


def payload(posts, shops=()):
    return {"meta": {"cities": {"台北市": [D]}}, "restaurants": list(shops), "latest_posts": list(posts)}


class TestDoors(unittest.TestCase):
    def collect(self, rows, *keys, name="taipei.csv"):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, name).write_text(HEAD + "".join(f"63,63,某里,1,{r}\n" for r in rows), encoding="utf-8-sig")
            return doors.collect(tmp, {D: set(keys)}).get(D, {})

    def row(self, street, lane, alley, number, dx=0):
        return f"{street},,{lane},{alley},{number},{XY[0] + dx},{XY[1]}"

    def test_twd97(self):
        lat, lng = doors.to_wgs84(306900.0, 2769900.0)
        self.assertAlmostEqual(lat, 25.0360, 3)
        self.assertAlmostEqual(lng, 121.5640, 3)
        self.assertEqual(doors.to_wgs84(250000, 0), (0.0, 121.0))

    def test_exact_door(self):
        found = self.collect([self.row("甲路２段", "", "", "１２號"), self.row("甲路２段", "", "", "１２號之１", 600), self.row("甲路２段", "", "", "３０號", 300)],
                             "甲路|2|||12", "甲路|2|||12-1", "甲路|2|||12-3", "甲路|2|||99")
        self.assertEqual({k: v[2:] for k, v in found.items()}, {"甲路|2|||12": [], "甲路|2|||12-1": []})  # 之幾號各有位置；12 之 3 沒有，鄰近的又對不上
        self.assertGreater(found["甲路|2|||12-1"][1] - found["甲路|2|||12"][1], .005)
        lat, lng = doors.to_wgs84(*XY)
        self.assertEqual(found["甲路|2|||12"], [lat, lng])

    def test_near_door_is_marked(self):
        found = self.collect([self.row("甲路", "5巷", "", "8號"), self.row("甲路", "5巷", "", "20號", 90)], "甲路||5||10", "甲路||5||11", "甲路||5||8-2", "甲路||5||31", "甲路||7||8")
        self.assertEqual({k: v[2:] for k, v in found.items()}, {"甲路||5||10": [1], "甲路||5||8-2": [1]})  # 對面的單號、差太多、別的巷子都不採用

    def test_near_door_needs_another_that_agrees(self):
        for rows in ([self.row("甲路", "", "", "8號")], [self.row("甲路", "", "", "8號"), self.row("甲路", "", "", "20號", 400)]):
            self.assertEqual(self.collect(rows, "甲路||||10"), {})

    def test_tourism_list_is_always_an_estimate(self):
        lat, lng = doors.to_wgs84(*XY)
        hotels = [{"PostalAddress": {"StreetAddress": f"某里甲路{n}號"}, "PositionLat": lat + n / 1e5, "PositionLon": lng} for n in (8, 12)]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "taipei-hotel.tour.json").write_text(json.dumps({"Language": "Zh_tw", "Hotels": hotels}), encoding="utf-8")
            found = doors.collect(tmp, {D: {"甲路||||8", "甲路||||40"}})
        self.assertEqual({k: v[2:] for k, v in found[D].items()}, {"甲路||||8": [1]})

    def crashes(self, spots, *keys, doors_csv="", name="taipei"):
        """spots 是 [(發生地點, 往東幾公尺)]，每起事故寫兩列（兩個當事人）。"""
        lat, lng = doors.to_wgs84(*XY)
        rows = "".join(f"2026,{place},A2,{lng + dx / 101000},{lat}\n" * 2 for place, dx in spots)
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(Path(tmp, f"{name}.crash.zip"), "w") as archive:
                archive.writestr("112A2_1.csv", "\ufeff發生年度,發生地點,事故類別名稱,經度,緯度\n" + rows + "資料說明\n")
                archive.writestr("manifest.csv", "name,description\n")
            if doors_csv:
                Path(tmp, "taipei.csv").write_text(HEAD + f"63,63,某里,1,{doors_csv}\n", encoding="utf-8-sig")
            return doors.collect(tmp, {D: set(keys)}).get(D, {})

    def test_file_only_affects_its_own_city(self):
        """旅館清單是全國的：宜蘭縣的檔案裡有台北的旅館，也不能改到台北的門牌。"""
        lat, lng = doors.to_wgs84(*XY)
        hotels = [{"PostalAddress": {"StreetAddress": f"甲路{n}號"}, "PositionLat": lat + n / 1e5, "PositionLon": lng} for n in (8, 12)]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "yilan-hotel.tour.json").write_text(json.dumps({"Hotels": hotels}), encoding="utf-8")
            self.assertEqual(doors.collect(tmp, {D: {"甲路||||8"}, "宜蘭市": {"甲路||||8"}}), {})

    def test_crash_sites_are_always_an_estimate(self):
        found = self.crashes([("臺北市大安區甲路2段8號前0.0公尺", 0), ("台北市大安區甲路二段１２號前5.0公尺附近", 30)], "甲路|2|||8", "甲路|2|||22", "甲路|2|||23", "甲路|2|||40")
        self.assertEqual({k: v[2:] for k, v in found.items()}, {"甲路|2|||8": [1], "甲路|2|||22": [1]})  # 對面又沒有更大的號碼、差太多的不採用

    def test_crash_sites_need_two_that_agree(self):
        place = "台北市大安區甲路8號前0.0公尺"
        self.assertEqual(self.crashes([(place, 0)], "甲路||||8"), {})  # 同一起事故的兩列只算一次
        self.assertEqual(self.crashes([(place, 0), (place, 400)], "甲路||||8"), {})
        self.assertEqual(len(self.crashes([(place, 0), (place, 20)], "甲路||||8")), 1)
        spots = [(place, 0), (place, 20), ("台北市大安區甲路10號前", 40), ("台北市大安區甲路12號前", 900)]
        self.assertEqual(len(self.crashes(spots, "甲路||||8")), 1)  # 四個裡錯一個還能用
        self.assertEqual(self.crashes(spots + [("台北市大安區甲路14號前", 700)], "甲路||||8"), {})

    def test_crash_sites_across_the_road(self):
        """同一側沒有紀錄時看對面，但前後的號碼都要有。"""
        below, above, far = (f"台北市大安區甲路{n}號前" for n in (7, 13, 15))
        self.assertEqual({k: v[2:] for k, v in self.crashes([(below, 0), (above, 40)], "甲路||||10").items()}, {"甲路||||10": [1]})
        self.assertEqual(self.crashes([(above, 40), (far, 60)], "甲路||||10"), {})
        self.assertEqual(self.crashes([(below, 0), (above, 400)], "甲路||||10"), {})

    def test_crash_sites_that_are_not_a_door(self):
        good = ("台北市大安區甲路8號前", 0)
        for place in ("台北市大安區甲路10號對面", "台北市大安區甲路10號燈桿前", "台北市大安區甲路10號前21.0公尺", "台北市大安區甲路10號往西約100公尺處",
                      "台北市大安區甲路電桿10號", "台北市大安區甲路路燈10號", "新北市永和區甲路10號前", "台北市大安區甲路與乙路口"):
            self.assertEqual(self.crashes([good, (place, 10)], "甲路||||8"), {}, place)

        for place in ("台北市大安區甲路10號前20.0公尺", "台北市大安區甲路10號之3附近"):
            self.assertEqual(len(self.crashes([good, (place, 10)], "甲路||||8")), 1, place)
        self.assertEqual(self.crashes([("台北市大安區甲路8之3號前", 0), ("台北市大安區甲路8號之3旁", 10)], "甲路||||8-3").keys(), {"甲路||||8-3"})

    def test_national_crash_file(self):
        """全國一年一檔：開頭寫 taiwan 就一次給所有縣市用；地址寫的行政區和座標對不上的不用。"""
        spots = [("台北市大安區甲路8號前", 0), ("台北市大安區甲路10號前", 20)]
        self.assertEqual(self.crashes(spots, "甲路||||8", name="taiwan-112"), self.crashes(spots, "甲路||||8"))
        self.assertEqual(self.crashes([("台北市信義區甲路8號前", 0), ("宜蘭縣宜蘭市甲路10號前", 20)], "甲路||||8", name="taiwan-112"), {})

    def test_crash_sites_with_a_sub_number(self):
        """「之幾」只用同一號的點，不拿隔壁號碼推。"""
        spots = [("台北市大安區甲路8號前", 0), ("台北市大安區甲路10號前", 20)]
        self.assertEqual(self.crashes(spots, "甲路||||8-2", "甲路||||12-2").keys(), {"甲路||||8-2"})

    def test_rural_crash_sites_need_the_same_number(self):
        """沒有路名的鄉下門牌不照順序排，只用同一個門牌的點。"""
        near = [("台北市大安區某里水尾10號前", 20), ("台北市大安區水尾6號前", 30)]
        self.assertEqual(self.crashes(near, "水尾||||8"), {})
        self.assertEqual(self.crashes([("台北市大安區某里3鄰水尾8號前", 0), *near], "水尾||||8", "水尾||||8-1").keys(), {"水尾||||8"})
        same = [("台北市大安區水尾8號前", 0), ("台北市大安區水尾8號旁", 30)]
        away = [(f"台北市大安區水尾{n}號前", 900 + n) for n in (4, 6, 10, 12)]
        self.assertEqual(self.crashes(same + away, "水尾||||8").keys(), {"水尾||||8"})  # 同一個門牌有兩個吻合的點就不看附近
        self.assertEqual(self.crashes([same[0], ("台北市大安區水尾8號旁", 300), *away], "水尾||||8"), {})
        self.assertEqual(self.crashes([same[0], *away], "水尾||||8"), {})

    def test_rural_door_in_the_area_column(self):
        rows = [f",水尾,,,８號之１,{XY[0]},{XY[1]}", f",,,,９號,{XY[0]},{XY[1]}"]
        self.assertEqual({k: v[2:] for k, v in self.collect(rows, "水尾||||8-1", "水尾||||9").items()}, {"水尾||||8-1": []})
        rows = [f",水尾,,,{n}號,{XY[0]},{XY[1]}" for n in (6, 10)]
        self.assertEqual(self.collect(rows, "水尾||||8"), {})  # 真門牌也不用附近的號碼推

    def test_refresh_keeps_real_doors(self):
        """只放一部分檔案重新整理時，推估的位置不能蓋掉已有的真正門牌。"""
        with tempfile.TemporaryDirectory() as tmp:
            path, site = Path(tmp, "doors.json"), Path(tmp, "site", "data")
            site.mkdir(parents=True)
            site.joinpath("restaurants.json").write_text(json.dumps(payload([])), encoding="utf-8")
            path.write_text(json.dumps({"meta": {}, "points": {D: {"甲路||||8": [25.0, 121.5], "甲路||||9": [25.0, 121.5, 1]}}}), encoding="utf-8")
            found = {D: {"甲路||||8": [25.1, 121.6, 1], "甲路||||9": [25.1, 121.6, 1], "甲路||||10": [25.1, 121.6]}}
            with mock.patch.object(doors, "ROOT", Path(tmp)), mock.patch.object(doors, "PATH", path), mock.patch.object(doors, "load", lambda: json.loads(path.read_text(encoding="utf-8"))), \
                    mock.patch.object(doors, "collect", return_value=found):
                doors.main([tmp])
            points = json.loads(path.read_text(encoding="utf-8"))["points"][D]
        self.assertEqual(points, {"甲路||||8": [25.0, 121.5], "甲路||||9": [25.1, 121.6, 1], "甲路||||10": [25.1, 121.6]})

    def test_real_doors_win_over_crash_sites(self):
        spots = [("台北市大安區甲路8號前", 90), ("台北市大安區甲路10號前", 95)]
        found = self.crashes(spots, "甲路||||8", "甲路||||10", doors_csv=self.row("甲路", "", "", "8號"))
        lat, lng = doors.to_wgs84(*XY)
        self.assertEqual({k: v[2:] for k, v in found.items()}, {"甲路||||8": [], "甲路||||10": [1]})  # 10 號附近沒有第二個門牌，改用事故資料
        self.assertEqual(found["甲路||||8"], [lat, lng])

    def test_same_road_name_far_apart_is_not_used(self):
        self.assertEqual(self.collect([self.row("甲路", "", "", "8號"), self.row("甲路", "", "", "8號", 900)], "甲路||||8"), {})

    def test_island_doors_without_street(self):
        """離島的門牌寫聚落或村里：「湖西村湖西141號」和食記寫的「湖西村141號」是同一戶。"""
        def door(number, lat, lng, **tags):
            return {"lat": lat, "lon": lng, "tags": {"addr:housenumber": number, **{f"addr:{k}": v for k, v in tags.items()}}}
        rows = {"penghu.osm.json": [door("141號", 23.58, 119.65, city="澎湖縣", district="湖西鄉", place="湖西", unit="1")],
                "lienchiang.osm.json": [door("273之8", 26.22, 119.99, city="連江縣", district="北竿鄉", street="塘岐村"),
                                        door("28", 25.9553, 119.9733, city="連江縣", district="莒光鄉", place="大坪村"),
                                        door("80", 26.158, 119.944, city="連江縣", district="南竿鄉", place="福沃村")]}
        with tempfile.TemporaryDirectory() as tmp:
            for name, elements in rows.items():
                Path(tmp, name).write_text(json.dumps(elements), encoding="utf-8")
            found = doors.collect(tmp, {"湖西鄉": {"湖西||||141-1"}, "北竿鄉": {"塘岐||||273-8"}, "莒光鄉": {"大坪||||28"}, "南竿鄉": {"福澳||||80"}})
        for address, district in (("澎湖縣湖西鄉湖西村141-1號", "湖西鄉"), ("連江縣北竿塘岐村273之8號", "北竿鄉"), ("連江縣莒光鄉東莒大坪村28號", "莒光鄉"),
                                  ("連江縣南竿鄉福沃村80號", "南竿鄉"), ("連江縣南竿鄉福澳村80號", "南竿鄉")):
            self.assertIsNotNone(doors.find(found, district, address), address)

    def test_find(self):
        points = {D: {"甲路||||8": [25.0, 121.5], "甲路||||9": [25.1, 121.6, 1]}}
        self.assertEqual(doors.find(points, D, "台北市大安區甲路8號1樓"), (25.0, 121.5, False))
        self.assertEqual(doors.find(points, D, "台北市大安區甲路9號"), (25.1, 121.6, True))
        for district, address in ((D, "台北市大安區甲路10號"), ("信義區", "台北市信義區甲路8號"), (D, None)):
            self.assertIsNone(doors.find(points, district, address))

    def test_published_file(self):
        data = doors.load()
        self.assertTrue(data["meta"]["sources"])
        for district, points in data["points"].items():
            for key, at in points.items():
                self.assertRegex(key, r"^[^|]+(\|\w*){3}\|\d+(-\d+)?$")
                self.assertTrue(21.8 < at[0] < 26.5 and 118.1 < at[1] < 122.1 and at[2:] in ([], [1]), (district, key, at))


class TestAdd(unittest.TestCase):
    POINTS = {D: {"甲路||||8": [25.03, 121.54], "乙街||||3": [25.031, 121.541, 1]}}
    AT = {"address": "台北市大安區甲路8號"}

    def add(self, posts, listed=(), shops=(), phones=None):
        data = payload(posts, shops)
        out = places.add(data, {D: list(listed)}, self.POINTS, phones)
        return data, out[D]

    def test_adds_the_shop_and_links_posts(self):
        data, listed = self.add([post(1, "甲家牛肉麵 好吃", **self.AT), post(2, "甲家牛肉麵 菜單", **self.AT), post(3, "別家")],
                                [{"name": "甲家牛肉麵", "kind": "牛肉麵"}], phones={"https://a.example/1": "27001234", "https://a.example/2": "27001234"})
        shop, = data["restaurants"]
        self.assertEqual((shop["name"], shop["lat"], shop["lng"], shop["at"], shop["phone"], shop["address"]),
                         ("甲家牛肉麵", 25.03, 121.54, "door", "02 2700 1234", self.AT["address"]))
        self.assertIn("牛肉麵", shop["cuisine"])
        self.assertEqual(shop["tags"], ["牛肉麵"])  # 招牌也搜得到
        self.assertEqual((len(shop["articles"]), shop["score"]["samples"], shop["score"]["overall"]), (2, 2, None))
        self.assertEqual([p.get("restaurant_id") for p in data["latest_posts"]], [shop["id"], shop["id"], None])
        self.assertEqual((data["meta"]["count"], data["meta"]["places_added"]), (1, 1))
        self.assertEqual(listed[0]["id"], shop["id"])

    def test_picks_stay_the_same(self):
        posts = [post(1, "甲家牛肉麵 好吃", **self.AT), post(2, "甲家牛肉麵 菜單", **self.AT), post(3, "【乙家小館】攻略", roundup=True, address="台北市大安區乙街3號"),
                 post(4, "丙家小館"), post(5, "丁家 一", address="台北市大安區丙路1號")]
        listed = {D: [{"name": "甲家牛肉麵"}, {"name": "乙家小館"}, {"name": "丙家小館"}, {"name": "丁家"}]}
        before = recommend.build(payload(posts), listed, cities=("台北市",))["台北市"][D]
        data, filled = self.add(posts, listed[D])
        after = recommend.build(data, {D: filled}, cities=("台北市",))["台北市"][D]
        self.assertEqual([(x["name"], x["authors"], x["posts"]) for x in after], [(x["name"], x["authors"], x["posts"]) for x in before])
        self.assertEqual({x["name"]: bool(x.get("id")) for x in after}, {"甲家牛肉麵": True, "乙家小館": True, "丙家小館": False, "丁家": False})
        self.assertEqual({r["name"]: r["at"] for r in data["restaurants"]}, {"甲家牛肉麵": "door", "乙家小館": "near"})

    def test_only_shops_that_can_be_recommended(self):
        at = self.AT
        for title, extra, item in (("甲家咖啡", at, {}), ("甲家小館 踩雷", at, {}), ("甲家小館", dict(at, sponsored=True), {}), ("甲家小館", at, {"chain": True}),
                                   ("甲家小館", at, {"closed": True}), ("甲家小館", {}, {})):
            data, _ = self.add([post(1, title, **extra)], [{"name": title[:4], **item}])
            self.assertEqual(data["restaurants"], [], (title, extra, item))

    def test_checked_address_wins(self):
        data, _ = self.add([post(1, "甲家小館", **self.AT)], [{"name": "甲家小館", "address": "台北市大安區乙街3號"}])
        self.assertEqual((data["restaurants"][0]["lat"], data["restaurants"][0]["address"]), (25.031, "台北市大安區乙街3號"))

    def test_same_shop_already_on_the_map(self):
        def on_map(**extra):
            return {"id": "node-1", "name": "甲家牛肉麵店", "district": D, "lat": 25.0301, "lng": 121.54, **extra}
        listed = {"name": "甲家牛肉麵", "match": ["家牛肉麵"]}
        for shop, item, joined in ((on_map(), listed, True), (on_map(phone="+886 2 2700 9999"), listed, False), (on_map(address="台北市大安區甲路99號"), listed, False),
                                   (on_map(lat=25.032), listed, False), (on_map(), dict(listed, id=None), False), (on_map(name="牛肉麵"), listed, False)):
            data, out = self.add([post(1, "甲家牛肉麵 好吃", **self.AT)], [item], [shop], {"https://a.example/1": "27001234"})
            self.assertEqual(len(data["restaurants"]), 1 if joined else 2, (shop, item))
            self.assertEqual(out[0]["id"] == "node-1", joined)
            self.assertEqual(data["latest_posts"][0]["restaurant_id"] == "node-1", joined)

    def test_two_look_alikes_are_left_alone(self):
        shops = [{"id": f"node-{n}", "name": "甲家牛肉麵店", "district": D, "lat": 25.03 + n / 1e5, "lng": 121.54} for n in (1, 2)]
        data, _ = self.add([post(1, "甲家牛肉麵 好吃", **self.AT)], [{"name": "甲家牛肉麵", "match": ["家牛肉麵"]}], shops)
        self.assertEqual(len(data["restaurants"]), 3)

    def test_same_name_at_two_doors(self):
        there = {"address": "台北市大安區乙街3號"}
        data, _ = self.add([post(1, "甲家小館 一", **self.AT), post(2, "甲家小館 二", **self.AT), post(3, "甲家小館 三", **there), post(4, "甲家小館 四", **there)])
        self.assertEqual(len({r["id"] for r in data["restaurants"]}), 2)

    def test_added_shops_do_not_decide_what_is_a_chain(self):
        chain = [{"id": f"node-{n}", "name": "甲家小館", "district": "信義區", "chain": True} for n in range(3)]
        listed = {D: [{"name": "甲家小館"}]}
        data, filled = self.add([post(1, "甲家小館 好吃", **self.AT)], listed[D], chain)
        self.assertEqual([x["name"] for x in recommend.build(data, {D: filled}, cities=("台北市",))["台北市"][D]], ["甲家小館"])

    def test_tie_order_and_authors(self):
        posts = [dict(post(1, t, author=a, **x), url=f"https://a.example/{t}") for t, a, x in (
            ("甲家牛肉麵 好吃", "甲", {}), ("乙家小館 好吃", "甲", self.AT), ("乙家小館 再訪", "甲", self.AT))]
        listed = [{"name": "甲家牛肉麵"}, {"name": "乙家小館"}]
        before = [x["name"] for x in recommend.build(payload(posts), {D: listed}, cities=("台北市",))["台北市"][D]]
        data, filled = self.add(posts, listed)
        self.assertEqual([x["name"] for x in recommend.build(data, {D: filled}, cities=("台北市",))["台北市"][D]], before)
        self.assertEqual(before, ["甲家牛肉麵", "乙家小館"])  # 同分時比店名，乙家不因補了地址就往前
        self.assertEqual(data["restaurants"][0]["score"]["samples"], 1)  # 同一位作者寫兩篇只算一位

    def test_posts_are_attached_to_a_shop_on_the_map(self):
        shop = {"id": "node-1", "name": "老店", "district": D, "lat": 25.03, "lng": 121.54}
        data, _ = self.add([post(1, "新名小館 好吃"), post(2, "新名小館 菜單")], [{"name": "新名小館", "id": "node-1"}], [shop])
        self.assertEqual((len(data["restaurants"]), len(shop["articles"]), shop["score"]["samples"]), (1, 2, 2))
        self.assertEqual(data["meta"]["places_added"], 0)
        self.assertEqual(shop["tags"], ["新名小館"])  # 食記用的店名也搜得到
        self.add([dict(post(3, "老店"), url="https://a.example/gone")], [], [dict(shop, articles=[post(9, "不在最新食記裡")])])

    def test_id_does_not_change(self):
        ids = {self.add([post(n, "甲家小館", **self.AT)], [{"name": "甲家小館"}])[0]["restaurants"][0]["id"] for n in (1, 2)}
        self.assertEqual(len(ids), 1)  # 收藏與分享連結靠它

    def test_branch_far_away_is_not_attached(self):
        shop = {"id": "node-1", "name": "甲家小館", "district": D, "lat": 25.04, "lng": 121.55}
        for item, count in (([], 0), ([{"name": "甲家小館", "id": "node-1"}], 2)):
            data, _ = self.add([post(1, "甲家小館 一", **self.AT), post(2, "甲家小館 二", **self.AT)], item, [dict(shop)])
            self.assertEqual(len(data["restaurants"][0].get("articles", [])), count)

    def test_phone_of_another_shop(self):
        other = {"id": "node-1", "name": "別家", "district": "信義區", "lat": 25.04, "lng": 121.57, "phone": "+886 2 2700 1234"}
        for shops, phone, item, expected in (([other], "27001234", {}, None), ([], "5-2231737", {}, None), ([], "27001234", {"phone": None}, None),
                                             ([dict(other, lat=25.03, lng=121.54)], "27001234", {}, "02 2700 1234")):
            data, _ = self.add([post(1, "甲家小館", **self.AT)], [{"name": "甲家小館", **item}], [dict(s) for s in shops], {"https://a.example/1": phone})
            self.assertEqual(data["restaurants"][-1].get("phone"), expected)

    def test_phone(self):
        for phones, expected in ((["27001234"], "02 2700 1234"), (["5-5346701", "5-5346701"], "05 534 6701"), (["4-22001234"], "04 2200 1234"), (["8-2311943"], "082 311943"), (["8-3622847"], "0836 22847"), (["8-7551234"], "08 755 1234"), (["27001234", "27005678"], None), ([], None)):
            self.assertEqual(places._phone(phones), expected, phones)


if __name__ == "__main__":
    unittest.main()
