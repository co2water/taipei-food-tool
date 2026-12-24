"""行政區判定：用 OSM 行政區界線（data/*-districts.json，ODbL）做點在多邊形內判斷。

OSM 店家多半沒有 addr:district，只靠地址判定會讓行政區篩選失效。
界線存成折線段即可，奇偶射線法不需要先組成封閉環。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
BOUNDARY_PATHS = tuple(sorted(DATA.glob("*-districts.json")))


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
    def load(cls, paths=BOUNDARY_PATHS):
        districts = {}
        for path in paths:
            with open(path, encoding="utf-8") as fh:
                districts.update(json.load(fh)["districts"])
        return cls(districts)

    def near(self, name, lat, lng, metres):
        """座標離某區的界線多近（在 metres 公尺內回 True）。"""
        if lat is None or lng is None:
            return False
        ky, kx = 111320.0, 111320.0 * math.cos(math.radians(lat))
        for other, _box, segments in self._districts:
            if other != name:
                continue
            for (lat1, lng1), (lat2, lng2) in segments:
                ax, ay, bx, by = (lng1 - lng) * kx, (lat1 - lat) * ky, (lng2 - lng) * kx, (lat2 - lat) * ky
                dx, dy = bx - ax, by - ay
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
                if math.hypot(ax + t * dx, ay + t * dy) <= metres:
                    return True
        return False

    def locate(self, lat, lng):
        """回傳行政區名；座標缺漏或不在涵蓋範圍內回 None。"""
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
