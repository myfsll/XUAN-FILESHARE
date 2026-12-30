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

    def test_kipay_amount_validation_enforces_gateway_limits(self):
        self.assertEqual(sin_district._validate_kipay_amount(1000), 1000)
        self.assertEqual(sin_district._validate_kipay_amount(100_000_000), 100_000_000)
        for amount in (0, 999, 100_000_001):
            with self.assertRaises(Exception):
                sin_district._validate_kipay_amount(amount)

    def test_cashback_checkout_keeps_kipay_minimum(self):
        cashback.configure("enabled", "ON")
        cashback.configure("use_enabled", "ON")
        cashback.manual_change(10, 70, 5000, "ADMIN_ADD", "Seed")
        product_id = sin_district.add_product("VIP Minimum", "test", 1500, "-100123")
        # A wallet larger than the product price must not reduce the invoice below Rp1,000.
        order = sin_district.create_order(70, {str(product_id): 1}, cashback_amount=500)
        self.assertEqual(order["total"], 1000)
        self.assertEqual(cashback.balance(70), 4500)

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



    def test_checkout_reserves_cashback_and_failed_payment_restores_it(self):
        cashback.configure("enabled","ON")
        cashback.configure("use_enabled","ON")
        cashback.manual_change(10,7,5000,"ADMIN_ADD","Seed")
        product_id=sin_district.add_product("VIP Test","test",25000,"-100123")
        order=sin_district.create_order(7,{str(product_id):1},cashback_amount=2500)
        self.assertEqual(order["total"],22500)
        self.assertEqual(cashback.balance(7),2500)
        self.assertTrue(sin_district.mark_payment_failed(order["order_ref"],"invoice failed"))
        self.assertEqual(cashback.balance(7),5000)
        self.assertEqual(cashback.history(7)[0]["kind"],"REFUND_REVERSAL")

    def test_paid_order_finalizes_used_cashback_and_earns_on_actual_payment(self):
        cashback.configure("enabled","ON")
        cashback.configure("rate",10)
        cashback.manual_change(10,8,5000,"ADMIN_ADD","Seed")
        product_id=sin_district.add_product("VIP Test","test",25000,"-100123")
        order=sin_district.create_order(8,{str(product_id):1},cashback_amount=2500)
        self.assertEqual(order["total"],22500)
        self.assertTrue(sin_district.mark_paid(order["order_ref"]))
        self.assertEqual(cashback.balance(8),4750)
        kinds=[x["kind"] for x in cashback.history(8)]
        self.assertEqual(kinds[:2],["EARNED","USED"])
        self.assertEqual(cashback.history(8)[0]["amount"],2250)
        self.assertTrue(sin_district.mark_paid(order["order_ref"]))
        self.assertEqual(cashback.balance(8),4750)

    def test_pending_order_never_earns_cashback(self):
        cashback.configure("enabled","ON")
        cashback.configure("rate",10)
        product_id=sin_district.add_product("VIP Test","test",25000,"-100123")
        order=sin_district.create_order(9,{str(product_id):1})
        self.assertEqual(cashback.apply_earned(order["order_ref"]),(0,None))
        self.assertEqual(cashback.balance(9),0)


    def test_cashback_defaults_off_and_can_be_toggled(self):
        self.assertEqual(cashback.setting("enabled"),"OFF")
        cashback.configure("enabled","ON")
        self.assertEqual(cashback.calculate_earned(10000),0)
        cashback.configure("rate",10)
        self.assertEqual(cashback.calculate_earned(10000),1000)
        cashback.configure("enabled","OFF")
        self.assertEqual(cashback.calculate_earned(10000),0)

    def test_expired_invoice_restores_reserved_cashback(self):
        cashback.configure("enabled","ON")
        cashback.manual_change(10,12,4000,"ADMIN_ADD","Seed")
        product_id=sin_district.add_product("VIP Test","test",20000,"-100123")
        order=sin_district.create_order(12,{str(product_id):1},cashback_amount=1500)
        sin_district._set_order_status(order["order_ref"],"awaiting_payment","Test invoice created")
        self.assertEqual(cashback.balance(12),2500)
        self.assertTrue(sin_district.mark_expired(order["order_ref"]))
        self.assertEqual(cashback.balance(12),4000)
        self.assertEqual(cashback.history(12)[0]["kind"],"REFUND_REVERSAL")

if __name__=="__main__":
    unittest.main()
