"""行政區判定：用 OSM 行政區界線（data/taipei-districts.json，ODbL）做點在多邊形內判斷。

OSM 店家多半沒有 addr:district，只靠地址判定會讓行政區篩選失效。
界線存成折線段即可，奇偶射線法不需要先組成封閉環。
"""
from __future__ import annotations

import json
from pathlib import Path

BOUNDARY_PATH = Path(__file__).resolve().parent.parent / "data" / "taipei-districts.json"


class DistrictLocator:
    def __init__(self, districts):
        self._districts = []
        for name, lines in districts.items():
            segments = [(a, b) for line in lines for a, b in zip(line, line[1:])]
            lats = [p[0] for line in lines for p in line]
            lngs = [p[1] for line in lines for p in line]
            box = (min(lats), min(lngs), max(lats), max(lngs))
            self._districts.append((name, box, segments))

    @classmethod
    def load(cls, path=BOUNDARY_PATH):
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh)["districts"])

    def locate(self, lat, lng):
        """回傳行政區名；座標缺漏或不在台北市內回 None。"""
        if lat is None or lng is None:
            return None
        for name, (south, west, north, east), segments in self._districts:
            if not (south <= lat <= north and west <= lng <= east):
                continue
            inside = False
            for (lat1, lng1), (lat2, lng2) in segments:
                if (lat1 > lat) != (lat2 > lat):
                    if lng < (lng2 - lng1) * (lat - lat1) / (lat2 - lat1) + lng1:
                        inside = not inside
            if inside:
                return name
        return None
