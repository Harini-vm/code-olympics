"""Adds up two shopping carts. It does not crash, but the second total is wrong."""


def add_item(name, price, cart=[]):
    cart.append((name, price))
    return cart


def total(cart):
    amount = 0
    for name, price in cart:
        amount += price
    return amount


asha = add_item("tea", 20)
ravi = add_item("cake", 80)
ravi_pays = total(ravi)
print("Ravi bought one cake for 80 and pays", ravi_pays)
