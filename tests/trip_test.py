"""Shares the cost of a group trip. It crashes far away from the real mistake. Can you see why?"""

SETTINGS = """
currency = INR
people = 4
budget =
"""

EXPENSES = """
train tickets, 2840
hostel, 6400
boat ride, 1,200
street food, 915
museum, 480
"""


def read_settings(text):
    settings = {}
    for line in text.strip().splitlines():
        key, _, value = line.partition("=")
        settings[key.strip()] = value
    return settings


def parse_amount(text):
    digits = text.replace(",", "").strip()
    if digits:
        return int(digits)


def add_up(text):
    total = 0
    for line in text.strip().splitlines():
        name, _, price = line.partition(",")
        amount = parse_amount(price)
        total += amount
    return total


def money_left(limit, spent):
    return limit - spent


def main():
    settings = read_settings(SETTINGS)
    budget = parse_amount(settings["budget"])
    people = parse_amount(settings["people"])
    spent = add_up(EXPENSES)
    print("Spent per person:", spent / people)
    left = money_left(budget, spent)
    print("Left to spend:", left)


main()
