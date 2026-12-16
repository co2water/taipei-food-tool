"""每人費用的判讀：句型取自真實食記的寫法，店名與金額為示範。離線。"""
import unittest

from pipeline import prices


def amount(text, title=""):
    found = prices.extract(title, text)
    return found and found.get("amount")


class TestStated(unittest.TestCase):
    def test_common_ways_to_say_per_person(self):
        for text, expected in (
                ("平日中午一人只要490元", 490), ("人均消費是1000元", 1000), ("平均一人約406元", 406),
                ("1個人300元吃到撐", 300), ("每人 1,480 元+10%", 1480), ("一人吃下來大概 $400~$500", 450),
                ("套餐$5,000/人", 5000), ("一個人吃了700出頭", 700), ("一個人200多元就能吃飽", 200),
                ("每人客單價大概500元左右", 500), ("一個人差不多500元", 500)):
            self.assertEqual(amount(text), expected, text)

    def test_set_price(self):
        self.assertEqual(amount("", "自助餐吃到飽只要688元！"), 688)
        self.assertEqual(amount("", "1388元日本和牛吃到飽"), 1388)
        self.assertEqual(amount("成人 $798+10%\n兒童 $399"), 798)

    def test_previous_clause_does_not_interfere(self):
        self.assertEqual(amount("可享30元折扣優惠，每人大概500元"), 500)
        self.assertEqual(amount("加服務費總共2,844元，平均一人約406元"), 406)

    def test_not_a_meal_for_one(self):
        for text in ("每人低消300元", "我們4個人吃了2600元", "兩個人吃了800元", "一人$200茶資好貴", "水資每人$90",
                     "每人訂金2,000元", "一個人要點滿1200元的門檻", "一個人就吃了快20顆", "白飯一人$55",
                     "一個人 2026 年去吃", "每人限時90分鐘"):
            self.assertIsNone(prices.extract("", text), text)


class TestMenu(unittest.TestCase):
    def test_estimates_have_no_amount(self):
        self.assertEqual(prices.extract("麵店", "乾麵 40元 湯 30元 滷蛋 15元 豆干 20元"), {"tier": "low", "basis": "menu"})
        self.assertEqual(prices.extract("鰻魚飯", "$700 $1,080 $1,180 $700"), {"tier": "mid", "basis": "menu"})

    def test_shared_or_borderline_is_unknown(self):
        self.assertIsNone(prices.extract("某某熱炒", "炒飯 80元 青菜 120元 魚 300元"))
        self.assertIsNone(prices.extract("某某店", "$420 $450 $500 $520"))
        self.assertIsNone(prices.extract("某某店", "40元 60元"))


class TestRestaurant(unittest.TestCase):
    def test_priority(self):
        shop = {"name": "某某", "cuisine": ["早餐"], "articles": [
            {"price": {"tier": "mid", "basis": "stated", "amount": 600}},
            {"price": {"tier": "low", "basis": "menu"}}]}
        self.assertEqual(prices.for_restaurant(shop), {"tier": "mid", "basis": "stated", "amount": 600})
        self.assertEqual(prices.for_restaurant({**shop, "price_per_person": 3500})["tier"], "high")

    def test_type_and_chain(self):
        self.assertEqual(prices.for_restaurant({"name": "阿明早餐", "cuisine": ["早餐"]}), {"tier": "low", "basis": "type"})
        self.assertEqual(prices.for_restaurant({"name": "星巴克", "chain": True, "cuisine": ["咖啡"]})["basis"], "type")
        self.assertIsNone(prices.for_restaurant({"name": "某某咖啡", "cuisine": ["咖啡"]}))
        self.assertIsNone(prices.for_restaurant({"name": "某某大飯店", "cuisine": ["麵食"]}))
        self.assertIsNone(prices.for_restaurant({"name": "某某", "cuisine": ["牛肉麵", "牛排"]}))

    def test_conflicting_estimates_are_unknown(self):
        self.assertIsNone(prices.for_restaurant({"name": "某某", "cuisine": ["麵食"], "articles": [
            {"price": {"tier": "low", "basis": "menu"}}, {"price": {"tier": "mid", "basis": "menu"}}]}))

    def test_tier_edges(self):
        self.assertEqual([prices.tier(n) for n in (500, 501, 3000, 3001)], ["low", "mid", "mid", "high"])


if __name__ == "__main__":
    unittest.main()
