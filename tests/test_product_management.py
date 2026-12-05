import os
import tempfile
import unittest

import sin_fileshare_db as db
import sin_district as district
import sin_product_admin as products


class ProductManagementDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "products.sqlite3")
        db.init_db()
        district.init_db()
        products.init_db()
        self.product_id = district.add_product(
            "VIP TEST", "Original description", 10000, "-100123456789", -1
        )

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.tmp.cleanup()

    def test_soft_delete_keeps_product_and_order_history(self):
        order = district.create_order(12345, {str(self.product_id): 1})
        before, after = products.deactivate_product(self.product_id, 9001)
        self.assertEqual(before["active"], 1)
        self.assertEqual(after["active"], 0)
        self.assertEqual(district.get_product(self.product_id)["active"], 0)
        self.assertEqual(district.list_products(active_only=True), [])
        historical = district.get_order(order["order_ref"])
        self.assertEqual(len(historical["items"]), 1)
        self.assertEqual(historical["items"][0]["product_name"], "VIP TEST")
        self.assertEqual(historical["items"][0]["unit_price"], 10000)

    def test_price_update_does_not_rewrite_existing_order_snapshot(self):
        order = district.create_order(12345, {str(self.product_id): 1})
        products.update_product_fields(self.product_id, {"price": 25000}, 9001)
        self.assertEqual(district.get_product(self.product_id)["price"], 25000)
        historical = district.get_order(order["order_ref"])
        self.assertEqual(historical["items"][0]["unit_price"], 10000)
        self.assertEqual(historical["total"], 10000)

    def test_product_id_is_stable_when_name_and_description_change(self):
        original_id = self.product_id
        products.update_product_fields(
            original_id, {"name": "VIP RENAMED", "description": "New description"}, 9001
        )
        changed = district.get_product(original_id)
        self.assertEqual(changed["product_id"], original_id)
        self.assertEqual(changed["name"], "VIP RENAMED")
        self.assertEqual(changed["description"], "New description")

    def test_duplicate_name_and_invalid_price_are_rejected(self):
        district.add_product("VIP OTHER", "desc", 20000, "-100123456789", -1)
        with self.assertRaisesRegex(ValueError, "Nama produk sudah digunakan"):
            products.update_product_fields(self.product_id, {"name": "VIP OTHER"}, 9001)
        with self.assertRaisesRegex(ValueError, "lebih besar dari nol"):
            products.update_product_fields(self.product_id, {"price": 0}, 9001)

    def test_double_soft_delete_is_rejected_and_audit_is_written(self):
        products.deactivate_product(self.product_id, 9001)
        with self.assertRaisesRegex(ValueError, "sudah berstatus INACTIVE"):
            products.deactivate_product(self.product_id, 9001)
        with db.connection() as conn:
            rows = conn.execute(
                "SELECT admin_id,action,product_id,success FROM district_product_audit ORDER BY audit_id"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["admin_id"], 9001)
        self.assertEqual(rows[0]["action"], "soft_delete")
        self.assertEqual(rows[0]["product_id"], self.product_id)
        self.assertEqual(rows[0]["success"], 1)


if __name__ == "__main__":
    unittest.main()


    def test_session_is_bound_to_admin_action_and_product(self):
        from types import SimpleNamespace
        context = SimpleNamespace(user_data={})
        token = products._session(context, self.product_id, "delete")
        self.assertIsNotNone(products._valid_session(context, token, self.product_id, "delete"))
        self.assertIsNone(products._valid_session(context, token, self.product_id, "change"))
        self.assertIsNone(products._valid_session(context, token, self.product_id + 1, "delete"))
        self.assertIsNone(products._valid_session(context, "other-token", self.product_id, "delete"))
