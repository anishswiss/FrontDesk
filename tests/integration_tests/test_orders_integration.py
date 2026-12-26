from business.shops import get_shop, get_shop_communications
from business.menu import get_menu_text, get_shop_with_menu_text
from business.notifications import _notify_owner_background

import os
import unittest

# Integration tests: they use the real database and send a real Telegram message.
# Skipped unless you opt in:  set RUN_INTEGRATION=1  (PowerShell: $env:RUN_INTEGRATION=1)
@unittest.skipUnless(os.getenv("RUN_INTEGRATION") == "1", "set RUN_INTEGRATION=1 to run")
class TestOrdersIntegration(unittest.IsolatedAsyncioTestCase):

    async def test_get_shop(self):
        shop = await get_shop('+19724335803')
        shop_name = shop.__getitem__("name")
        self.assertEqual(shop_name, "Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas")

    async def test_get_menu_text(self):
        shop = await get_shop('+19724335803')
        print(shop)
        shop_id = shop.__getitem__("id")
        menu_text = await get_menu_text(shop_id)
        print(menu_text)
        menu_keyterms = shop.__getitem__("speech_hints")
        print("Speech Hints")
        print(menu_keyterms)

    async def test_notify_owner_background(self): 
        owner_chat_id = 8363660656
        #await _notify_owner_background(owner_chat_id, 'New order for Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas\nCustomer: Anish (+18012321550)\nType: pickup\n- 2 x CHICKEN MANCHURIAN\n- 2 x MANGO LASSI',22)
        await _notify_owner_background('telegram', str(owner_chat_id),
                                       'New order for Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas\nCustomer: Drew (+18012321550)\nType: pickup\n- 1 x CHILLI CHICKEN',23)

    async def testget_shop_with_menu_text(self):
        inbound_number = '+19724335803'
        shop_with_menu_texts = await get_shop_with_menu_text(inbound_number)
        print(shop_with_menu_texts)

    async def test_shop_communication(self):
        inbound_number = '+19724335803'
        shop = await get_shop(inbound_number)
        shop_id = shop["id"]
        shopCommunications = await get_shop_communications(shop_id)
        print(shopCommunications)
        self.assertTrue(any(c["channel"] == "telegram" for c in shopCommunications))
        
if __name__ == "__main__":
    unittest.main()