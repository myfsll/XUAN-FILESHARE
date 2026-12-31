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
        self.assertEqual(cashback.balance(70), 5000)  # reservation does not deduct before PAID


    def _reservation(self, order_ref):
        with db.connection() as c:
            row=c.execute("SELECT * FROM cashback_reservations WHERE order_id=?",(order_ref,)).fetchone()
            return dict(row) if row else None

    def test_pending_keeps_wallet_unchanged_then_paid_deducts_once(self):
        cashback.configure("enabled","ON")
        cashback.configure("use_enabled","ON")
        cashback.manual_change(1,31,10000,"ADMIN_ADD","Seed")
        product=sin_district.add_product("VIP Deferred","test",20000,"-100123")
        order=sin_district.create_order(31,{str(product):1},cashback_amount=6000)
        self.assertEqual(cashback.balance(31),10000)
        self.assertEqual(self._reservation(order["order_ref"])["state"],"RESERVED")
        self.assertEqual(cashback.history(31)[0]["kind"],"ADMIN_ADD")
        self.assertTrue(sin_district.mark_paid(order["order_ref"]))
        self.assertEqual(cashback.balance(31),4000)
        self.assertEqual([x["kind"] for x in cashback.history(31)].count("USED"),1)
        self.assertTrue(sin_district.mark_paid(order["order_ref"]))
        self.assertEqual(cashback.balance(31),4000)
        self.assertEqual([x["kind"] for x in cashback.history(31)].count("USED"),1)

    def test_two_orders_cannot_reserve_the_same_wallet_balance(self):
        cashback.configure("enabled","ON")
        cashback.configure("use_enabled","ON")
        cashback.manual_change(1,32,6000,"ADMIN_ADD","Seed")
        product=sin_district.add_product("VIP Concurrent","test",20000,"-100123")
        first=sin_district.create_order(32,{str(product):1},cashback_amount=6000)
        with self.assertRaises(ValueError):
            sin_district.create_order(32,{str(product):1},cashback_amount=6000)
        self.assertEqual(cashback.balance(32),6000)
        self.assertEqual(self._reservation(first["order_ref"])["state"],"RESERVED")
        with self.assertRaises(ValueError):
            cashback.manual_change(99,32,1,"ADMIN_DEDUCT","Should not consume reserved funds")
        self.assertEqual(cashback.balance(32),6000)

    def test_deferred_reservation_survives_restart_and_release_does_not_refund(self):
        cashback.configure("enabled","ON")
        cashback.configure("use_enabled","ON")
        cashback.manual_change(1,33,9000,"ADMIN_ADD","Seed")
        product=sin_district.add_product("VIP Restart","test",20000,"-100123")
        order=sin_district.create_order(33,{str(product):1},cashback_amount=5000)
        cashback.init_db()
        sin_district.init_db()
        self.assertEqual(cashback.balance(33),9000)
        self.assertEqual(self._reservation(order["order_ref"])["state"],"RESERVED")
        self.assertTrue(cashback.release_reservation(order["order_ref"],"cancelled"))
        self.assertEqual(cashback.balance(33),9000)
        self.assertEqual(self._reservation(order["order_ref"])["state"],"RELEASED")

    def test_cancelled_or_expired_deferred_reservation_never_changes_wallet(self):
        cashback.configure("enabled","ON")
        cashback.configure("use_enabled","ON")
        cashback.manual_change(1,34,8000,"ADMIN_ADD","Seed")
        product=sin_district.add_product("VIP Release","test",20000,"-100123")
        order=sin_district.create_order(34,{str(product):1},cashback_amount=3000)
        self.assertEqual(cashback.balance(34),8000)
        self.assertTrue(cashback.release_reservation(order["order_ref"],"cancelled"))
        self.assertEqual(cashback.balance(34),8000)
        self.assertFalse(cashback.release_reservation(order["order_ref"],"duplicate release"))
        self.assertEqual(cashback.balance(34),8000)

    def test_legacy_unpaid_reservation_is_restored_once_during_migration(self):
        cashback.manual_change(1,35,10000,"ADMIN_ADD","Seed")
        with db.connection() as c:
            c.execute("UPDATE cashback_wallets SET balance=4000 WHERE user_id=35")
            c.execute("""INSERT INTO district_orders(order_ref,user_id,subtotal,discount,total,status)
                         VALUES('LEGACY-PENDING',35,20000,0,14000,'awaiting_payment')""")
            c.execute("""INSERT INTO cashback_reservations(
                         order_id,user_id,amount,balance_before,balance_after,state,reservation_mode)
                         VALUES('LEGACY-PENDING',35,6000,10000,4000,'RESERVED','LEGACY_DEDUCTED')""")
        self.assertEqual(cashback.balance(35),10000)
        self.assertEqual(self._reservation("LEGACY-PENDING")["reservation_mode"],"DEFERRED")
        self.assertEqual([x["kind"] for x in cashback.history(35)].count("REFUND_REVERSAL"),1)
        cashback.init_db()
        self.assertEqual(cashback.balance(35),10000)
        self.assertEqual([x["kind"] for x in cashback.history(35)].count("REFUND_REVERSAL"),1)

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
        self.assertEqual(cashback.balance(7),5000)
        reservation = self._reservation(order["order_ref"])
        self.assertEqual(reservation["state"],"RESERVED")
        self.assertEqual(reservation["reservation_mode"],"DEFERRED")
        sin_district._set_order_status(order["order_ref"],"awaiting_payment","Invoice created")
        self.assertTrue(sin_district.mark_payment_failed(order["order_ref"],"gateway failed"))
        self.assertEqual(cashback.balance(7),5000)
        self.assertEqual(self._reservation(order["order_ref"])["state"],"RELEASED")
        self.assertFalse(any(x["kind"]=="REFUND_REVERSAL" for x in cashback.history(7)))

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
        self.assertEqual(cashback.balance(12),4000)
        self.assertTrue(sin_district.mark_expired(order["order_ref"]))
        self.assertEqual(cashback.balance(12),4000)
        self.assertFalse(any(x["kind"]=="REFUND_REVERSAL" for x in cashback.history(12)))

if __name__=="__main__":
    unittest.main()
