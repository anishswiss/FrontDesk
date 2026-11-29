from business.orders import get_restaurant, get_menu_text, _notify_owner_background
import unittest

class TestOrders(unittest.IsolatedAsyncioTestCase):

    def test_get_restaurant(self):
        restaurant = get_restaurant('+19724335803')
        restaurant_name = restaurant.__getitem__("name")
        self.assertEqual(restaurant_name, "Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas")
    
    def test_get_menu_text(self):
        restaurant = get_restaurant('+19724335803')
        print(restaurant)
        restaurant_id = restaurant.__getitem__("id")
        menu_text = get_menu_text(restaurant_id)
        print(menu_text)
        menu_keyterms = restaurant.__getitem__("speech_hints")
        print("Speech Hints")
        print(menu_keyterms)

    async def test_notify_owner_background(self): 
        owner_chat_id = 8363660656
        #await _notify_owner_background(owner_chat_id, 'New order for Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas\nCustomer: Anish (+18012321550)\nType: pickup\n- 2 x CHICKEN MANCHURIAN\n- 2 x MANGO LASSI',22)
        await _notify_owner_background(owner_chat_id, 
                                       'New order for Bay Leaf Garden | Kerala & Indian Restaurant | Carrollton, Texas\nCustomer: Drew (+18012321550)\nType: pickup\n- 1 x CHILLI CHICKEN',23)


if __name__ == "main":
    unittest.main()