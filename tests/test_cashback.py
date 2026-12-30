import os
import tempfile
import unittest

import sin_fileshare_db as db
import cashback
import sin_district


class CashbackWalletTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=db.DB_PATH
        db.DB_PATH=os.path.join(self.temp.name,"wallet.sqlite3")
        db.init_db()
        sin_district.init_db()
        cashback.init_db()

    def tearDown(self):
        db.DB_PATH=self.old
        self.temp.cleanup()

    def test_wallet_persists_and_manual_add_deduct_is_audited(self):
        before,after=cashback.manual_change(10,123,5000,"ADMIN_ADD","Bonus")
        self.assertEqual((before,after),(0,5000))
        before,after=cashback.manual_change(10,123,2000,"ADMIN_DEDUCT","Koreksi")
        self.assertEqual((before,after),(5000,3000))
        rows=cashback.history(123)
        self.assertEqual([r["kind"] for r in rows],["ADMIN_DEDUCT","ADMIN_ADD"])
        self.assertEqual(rows[0]["admin_id"],10)
        self.assertEqual(cashback.balance(123),3000)

    def test_deduct_cannot_make_wallet_negative(self):
        with self.assertRaises(ValueError):
            cashback.manual_change(1,2,100,"ADMIN_DEDUCT","test")
        self.assertEqual(cashback.balance(2),0)

    def test_percentage_and_fixed_calculation(self):
        cashback.configure("enabled","ON")
        cashback.configure("kind","PERCENTAGE")
        cashback.configure("rate",10)
        self.assertEqual(cashback.calculate_earned(25000),2500)
        cashback.configure("kind","FIXED")
        cashback.configure("fixed",1500)
        self.assertEqual(cashback.calculate_earned(25000),1500)

    def test_minimum_and_maximum_caps(self):
        cashback.configure("enabled","ON")
        cashback.configure("minimum_purchase",20000)
        cashback.configure("maximum_per_order",1000)
        cashback.configure("rate",10)
        self.assertEqual(cashback.calculate_earned(19999),0)
        self.assertEqual(cashback.calculate_earned(25000),1000)

    def test_ledger_order_id_unique_prevents_duplicate_award(self):
        cashback.configure("enabled","ON")
        cashback.configure("rate",10)
        with db.connection() as c:
            c.execute("INSERT INTO district_orders(order_ref,user_id,subtotal,discount,total,status) VALUES('O-1',7,25000,0,25000,'preparing')")
        # apply_earned reads the same order through SIN DISTRICT.
        self.assertEqual(cashback.apply_earned("O-1"),(2500,2500))
        self.assertEqual(cashback.apply_earned("O-1"),(0,2500))
        self.assertEqual(cashback.balance(7),2500)


if __name__=="__main__":
    unittest.main()
