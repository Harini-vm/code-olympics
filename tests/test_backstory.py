"""Run with: python -m unittest discover tests"""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import describe  # noqa: E402
from causes import argument_reads, statements_by_line  # noqa: E402

NODE = shutil.which("node")


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()

    def run_tool(self, *arguments):
        command = [sys.executable, str(ROOT / "backstory.py")]
        return subprocess.run([*command, *map(str, arguments)], cwd=self.folder, capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120)

    def record(self, source, *arguments, name="script.py"):
        """Run a script through the tool. Return the recording in the page, after checking the page is there."""
        script = self.folder / name
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(textwrap.dedent(source), "utf-8")
        self.process = self.run_tool(script, *arguments)
        self.page = self.folder / (script.stem + ".backstory.html")
        self.assertTrue(self.page.exists(), self.process.stderr)
        return json.loads(re.search(r'id="recording">(.*?)</script>', self.page.read_text("utf-8"), re.S)[1])

    def values(self, data, step=-1):
        return {name: data["variables"][state]["value"] for name, state in data["steps"][step]["vars"].items()}

    def chain(self, source, variable=""):
        if not NODE:
            self.skipTest("node is not installed, so the page's JavaScript cannot run here")
        self.record(source)
        result = subprocess.run([NODE, str(ROOT / "tests/chain_test.js"), str(self.page), variable],
                                capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(result.stdout)


class HowScriptsEnd(Case):
    def test_crash_in_nested_calls_starts_at_the_failing_line(self):
        data = self.record("""\
            def inner(x):
                return 10 / x
            def outer(x):
                return inner(x - 1)
            outer(1)
            """)
        self.assertEqual(data["headline"], "ZeroDivisionError: division by zero")
        start = data["steps"][data["start"]]
        self.assertEqual((start["name"], start["line"]), ("inner", 2))
        self.assertEqual(self.process.returncode, 1)
        self.assertIn("Traceback", self.process.stderr)
        self.assertNotIn("backstory.py\", line", self.process.stderr)

    def test_crash_position_survives_cleanup_code(self):
        data = self.record("""\
            def tidy():
                done = True
            def work():
                try:
                    return {}["missing"]
                finally:
                    tidy()
            work()
            """)
        self.assertEqual(data["steps"][data["start"]]["line"], 5)

    def test_error_thrown_into_a_generator_that_never_ran(self):
        data = self.record("def g():\n    yield 1\nt = g()\nt.throw(ValueError('early'))\n")
        self.assertEqual(data["steps"][data["start"]]["line"], 4)

    def test_script_that_does_not_crash(self):
        data = self.record("x = 1\ny = x + 1\n")
        self.assertEqual((data["headline"], self.process.returncode), ("Finished, no error", 0))
        self.assertEqual(self.values(data), {"x": "1", "y": "2"})

    def test_empty_script(self):
        data = self.record("")
        self.assertEqual(self.process.returncode, 0)
        self.assertTrue(data["steps"])

    def test_sys_exit_codes(self):
        self.assertIn("SystemExit: 3", self.record("import sys\nsys.exit(3)\n")["headline"])
        self.assertEqual(self.process.returncode, 3)
        self.record("import sys\nsys.exit('bad input')\n")
        self.assertEqual(self.process.returncode, 1)
        self.assertIn("bad input", self.process.stderr)

    def test_ctrl_c(self):
        data = self.record("import signal\nx = 5\nsignal.raise_signal(signal.SIGINT)\nwhile True: pass\n")
        self.assertIn("KeyboardInterrupt", data["headline"])
        self.assertEqual(self.values(data, data["start"])["x"], "5")

    def test_ctrl_c_in_a_long_loop_keeps_the_last_steps(self):
        data = self.record("""\
            import signal
            n = 0
            while True:
                n += 1
                if n == 9000:
                    signal.raise_signal(signal.SIGINT)
            """)
        self.assertIn("KeyboardInterrupt", data["headline"])
        self.assertEqual(len(data["steps"]), 5_000)
        self.assertEqual(self.values(data, data["start"] - data["oldest"])["n"], "9000")

    def test_runaway_recursion(self):
        data = self.record("def down(n):\n    return down(n + 1)\ndown(0)\n")
        self.assertIn("RecursionError", data["headline"])
        self.assertEqual(data["steps"][data["start"]]["name"], "down")
        self.assertGreater(int(self.values(data, data["start"])["n"]), 900)

    def test_recursion_that_works_without_the_tool_still_works(self):
        data = self.record("def down(n):\n    return 0 if n == 0 else down(n - 1)\nx = down(950)\n")
        self.assertEqual(data["headline"], "Finished, no error")


class BadInput(Case):
    def assert_refused(self, *arguments):
        process = self.run_tool(*arguments)
        self.assertEqual(process.returncode, 1)
        self.assertNotIn("Traceback", process.stderr)
        self.assertEqual(list(self.folder.glob("*.html")), [])
        return process.stderr

    def test_no_arguments(self):
        self.assertIn("Usage", self.assert_refused())

    def test_missing_file_and_folder(self):
        self.assertIn("nope.py", self.assert_refused("nope.py"))
        self.assert_refused(self.folder)

    def test_page_that_cannot_be_saved(self):
        (self.folder / "script.py").write_text("print('ran')\n")
        (self.folder / "script.backstory.html").mkdir()
        process = self.run_tool("script.py")
        self.assertEqual((process.returncode, process.stdout), (1, "ran\n"))
        self.assertIn("script.backstory.html", process.stderr)
        self.assertNotIn("Traceback", process.stderr)

    def test_syntax_error_names_the_line(self):
        (self.folder / "bad.py").write_text("x = 1\ny = = 2\n")
        self.assertIn("line 2", self.assert_refused("bad.py"))

    def test_binary_file(self):
        (self.folder / "bad.py").write_bytes(b"\xff\xfe\x00\x01")
        self.assert_refused("bad.py")
        (self.folder / "bad.py").write_bytes(b"x = 1\x00")
        self.assert_refused("bad.py")


class Environment(Case):
    def test_script_sees_its_usual_surroundings(self):
        (self.folder / "helper.py").write_text("def double(x):\n    return x * 2\n")
        data = self.record("""\
            import sys
            from helper import double
            arguments = sys.argv[1:]
            main = __name__ == "__main__"
            same = sys.modules["__main__"].main
            twice = double(4)
            """, "a b", "--flag")
        self.assertEqual(self.values(data), {"arguments": "['a b', '--flag']", "main": "True", "same": "True",
                                             "twice": "8"})

    def test_spaces_and_unicode_in_path_and_code(self):
        data = self.record('नाम = "ஹரிணி 🎉"\n', name="my folder/café.py")
        self.assertEqual(self.values(data), {"नाम": "'ஹரிணி 🎉'"})

    def test_html_in_the_script_stays_text(self):
        source = 'x = "</script><script>alert(1)</script><img src=x onerror=alert(2)>"\ny = "{{code}}{{recording}}"\n'
        data = self.record(source)
        self.assertIn("</script>", self.values(data)["x"])
        self.assertEqual(self.page.read_text("utf-8").count("</script>"), 2)

    def test_page_makes_no_requests(self):
        for name in ("page.html", "page.js"):
            self.assertNotRegex((ROOT / name).read_text("utf-8"), r"https?:|src=|href=|@import|url\(|fetch|XMLHttp")


class Values(Case):
    def test_own_repr_is_never_called(self):
        data = self.record("""\
            class Bad:
                def __init__(self):
                    self.size = 3
                def __repr__(self):
                    raise RuntimeError("repr was called")
            class Slots:
                __slots__ = ("a",)
            from collections import deque
            one = Bad()
            many = deque([one])
            slots = Slots()
            """)
        self.assertEqual(data["headline"], "Finished, no error")
        values = self.values(data)
        self.assertEqual(values["one"], "Bad('size': 3)")
        self.assertEqual((values["many"], values["slots"]), ("<deque…>", "<Slots…>"))

    def test_huge_values_are_shortened_and_marked(self):
        loop = []
        loop.append(loop)
        for value in ("x" * 10**7, b"x" * 10**7, list(range(10**6)), {i: i for i in range(10**5)}, 10**5000, loop):
            text = describe.describe(value)
            self.assertIn("…", text)
            self.assertLess(len(text), 1_000)

    def test_small_values_are_complete(self):
        for value in (None, True, 1.5, "a", b"a", [1, (2,)], {"a": {1}}, [], {}, ""):
            self.assertNotIn("…", describe.describe(value))

    def test_subclass_that_breaks_looping(self):
        class Odd(list):
            def __iter__(self):
                raise RuntimeError
            __len__ = __iter__
        self.assertEqual(describe.describe(Odd([1, 2])), "[1, 2]")


class Why(Case):
    """The heart of the tool: each chain must be true, and must stop where it is not certain."""

    def words(self, chain):
        return [link["value"] for link in chain]

    def test_chain_through_arguments_and_returns(self):
        chain = self.chain("""\
            def read(text):
                if text:
                    return int(text)
            def double(number):
                return number * 2
            field = ""
            price = read(field)
            double(price)
            """)
        self.assertEqual(self.words(chain), ["number = None", "price = None", "read() at step 5 = None", "text = ''",
                                             "field = ''"])
        self.assertIn("without a return", chain[2]["why"])
        self.assertIn("trail ends here", chain[-1]["why"])

    def test_sample_script_leads_back_to_the_empty_setting(self):
        chain = self.chain((ROOT / "tests/trip_test.py").read_text("utf-8"))
        self.assertTrue(chain[0]["rest"][0].startswith("51: left = money_left("))
        self.assertTrue(chain[-1]["rest"][0].startswith("22: settings[key.strip()] = value"))
        self.assertIn("value = ''", chain[-1]["rest"])

    def test_sample_without_a_crash_leads_to_the_shared_cart(self):
        source = (ROOT / "tests/cart_test.py").read_text("utf-8")
        chain = self.chain(source)
        self.assertEqual(self.words(chain)[0], "ravi_pays = 100")
        self.assertIn("ravi = [('tea', 20), ('cake', 80)]", chain[0]["rest"])
        chain = self.chain(source, "ravi")
        self.assertTrue(chain[-1]["rest"][0].startswith("5: cart.append("))
        self.assertIn("cart = [('tea', 20)]", chain[-1]["rest"])
        # Before that line, the cart came with a call that passes none, so it must be the default.
        data = self.record(source)
        before = [step for step in data["steps"] if step["line"] == 5][1]
        cart = data["variables"][before["vars"]["cart"]]
        self.assertEqual((cart["value"], cart["how"]), ("[('tea', 20)]", "argument"))
        self.assertEqual(data["steps"][cart["origin"]]["line"], 17)

    def test_explicit_return_none_is_not_called_a_missing_return(self):
        chain = self.chain("def f():\n    return None\nx = f()\nx + 1\n")
        self.assertIn("gave it back here", chain[1]["why"])

    def test_return_inside_finally_block(self):
        chain = self.chain("def f():\n    try:\n        return None\n    finally:\n        y = 1\nx = f()\nx + 1\n")
        self.assertIn("gave it back here", chain[1]["why"])
        self.assertEqual(chain[1]["rest"], ["3: return None"])

    def test_return_that_failed_does_not_count_as_returning(self):
        source = "def f(t):\n    try:\n        return int(t)\n    except ValueError:\n        pass\nx = f('a')\nx + 1\n"
        chain = self.chain(source)
        self.assertIn("without a return", chain[1]["why"])

    def test_two_inputs_are_offered_and_not_guessed(self):
        chain = self.chain("a = 2\nb = 3\nc = a + b\nc.x\n")
        self.assertEqual(self.words(chain), ["c = 5"])
        self.assertIn("look wrong? Click it", chain[0]["why"])
        self.assertEqual(chain[0]["rest"], ["3: c = a + b", "a = 2", "b = 3"])

    def test_equal_value_is_not_taken_for_the_cause(self):
        chain = self.chain("a = 5\nb = 0\nc = a - b\nc.x\n")
        self.assertEqual(self.words(chain), ["c = 5"])
        self.assertEqual(chain[0]["rest"], ["3: c = a - b", "a = 5", "b = 0"])

    def test_comprehension_name_is_not_the_outer_variable(self):
        chain = self.chain("x = None\ny = [x for x in [1, 2]]\nx + 1\n")
        self.assertEqual(chain[0]["rest"], ["1: x = None"])
        chain = self.chain("def f(a):\n    return a + 1\ny = None\nz = [f(y) for y in [None]]\n")
        self.assertNotIn("3: y = None", str(chain))

    def test_failed_next_is_not_blamed(self):
        chain = self.chain("x = None\ntry:\n    x = next(iter([]))\nexcept StopIteration:\n    pass\nx + 1\n")
        self.assertEqual(chain[0]["rest"], ["1: x = None"])

    def test_loop_that_sets_the_same_value_again(self):
        chain = self.chain("x = None\nfor x in [None]:\n    x + 1\n")
        self.assertEqual(chain[0]["rest"][0], "2: for x in [None]:")
        chain = self.chain("x = None\nx: object = None\nx + 1\n")
        self.assertEqual(chain[0]["rest"][0], "2: x: object = None")

    def test_one_line_return_is_not_called_a_missing_return(self):
        chain = self.chain("def f(a, b):\n    if a: return b\nx = f(1, None)\nx + 1\n")
        self.assertIn("gave it back here", chain[1]["why"])
        self.assertEqual(chain[1]["rest"], ["2: if a: return b", "a = 1", "b = None"])

    def test_missing_return_does_not_blame_the_last_statement(self):
        chain = self.chain("def f(a):\n    b = a\nx = f(5)\nx + 1\n")
        self.assertIn("without a return", chain[1]["why"])
        self.assertEqual(chain[1]["rest"], ["2: b = a"])

    def test_call_inside_a_comprehension(self):
        # The None comes from `data`. Python 3.12 runs the comprehension inside the line, and 3.11 as a function.
        chain = self.chain("def half(n):\n    return n / 2\ndata = [4, None]\nbonus = 0\n"
                           "print([half(x if x is None else x + bonus) for x in data])\n")
        self.assertEqual(chain[0]["value"], "n = None")
        self.assertIn("data = [4, None]", chain[0]["rest"])
        self.assertNotIn("bonus = 0", self.words(chain))
        # The loop variable can have the name of a variable outside.
        chain = self.chain("def half(n):\n    return n / 2\na = 4\nb = None\nprint([half(a) for a in [a, b]])\n")
        self.assertIn("b = None", chain[0]["rest"])

    def test_opens_at_a_none_inside_an_object(self):
        chain = self.chain("class Item:\n    def __init__(self, cost):\n        self.cost = cost\n"
                           "total = 0\nitem = Item(None)\nitems = [item]\ntotal += 2 * items[0].cost\n")
        self.assertEqual(chain[0]["value"], "items = [Item('cost': None)]")

    def test_long_chain_stops_and_can_go_on(self):
        chain = self.chain("def down(n):\n    return 1 / n if n == 0 else down(n - 1)\ndown(40)\n")
        self.assertEqual((len(chain), chain[-1]["value"], chain[-1]["rest"][-1]), (25, "n = 24", "n = 25"))

    def test_two_statements_on_the_last_line(self):
        chain = self.chain("def f(p):\n    q = p; r = 0\nx = f(5)\nx + 1\n")
        self.assertIn("without a return", chain[1]["why"])
        self.assertEqual(chain[1]["rest"], ["2: q = p; r = 0"])
        chain = self.chain("def f(p):\n    q = p; return\nx = f(5)\nx + 1\n")
        self.assertIn("gave it back here", chain[1]["why"])
        self.assertEqual(self.words(chain), ["x = None", "f() at step 3 = None"])
        self.assertEqual(chain[1]["rest"], ["2: q = p; return", "p = 5"])

    def test_explicit_self_does_not_shift_the_arguments(self):
        chain = self.chain("class A:\n    def f(self, x=None):\n        return x + 1\na = A()\nA.f(a)\n", "x")
        self.assertIn("not certain", chain[0]["why"])

    def test_callback_with_the_same_name_is_uncertain(self):
        chain = self.chain("def f(x):\n    return x + 1\na = 1\nb = [*map(f, [None])] + [f(a)]\n")
        self.assertIn("not certain", chain[0]["why"])

    def test_function_that_ends_with_a_loop(self):
        chain = self.chain("def f(items):\n    for item in items:\n        pass\nx = f([])\nx + 1\n")
        self.assertIn("without a return", chain[1]["why"])
        self.assertEqual(chain[1]["rest"], ["2: for item in items:"])

    def test_unpacked_result_is_offered(self):
        chain = self.chain("def f(k):\n    return k, None\nn = 1\na, b = f(n)\nb + 1\n")
        self.assertEqual(self.words(chain), ["b = None"])
        self.assertIn("f() at step 4 = (1, None)", chain[0]["rest"])

    def test_wrapped_function(self):
        chain = self.chain("""\
            def forget(function):
                def wrapper(x):
                    function(x)
                return wrapper
            @forget
            def double(x):
                return x * 2
            y = double(4)
            y + 1
            """)
        self.assertTrue(chain[0]["rest"][0].endswith("y = double(4)"))
        self.assertNotIn("double() at", str(chain))

    def test_same_none_in_two_places(self):
        chain = self.chain("def f():\n    global g\n    q = 1; g = None\ng = h = 1; f()\ng + 1\n")
        self.assertIn("while this line ran", chain[0]["why"])

    def test_literal_argument_is_not_blamed_on_a_neighbour(self):
        chain = self.chain("def f(x, y):\n    return x / y\nzero = 0\nf(zero, 0)\n", "y")
        self.assertEqual(self.words(chain), ["y = 0"])
        self.assertIn("trail ends here", chain[0]["why"])

    def test_star_arguments_are_reported_as_uncertain(self):
        chain = self.chain("def f(x):\n    return x + 1\nvalues = [None]\nf(*values)\n")
        self.assertIn("not certain", chain[0]["why"])

    def test_result_of_a_call_is_no_reason_for_its_own_argument(self):
        chain = self.chain("def f(x):\n    return x\ny = f(*[None])\ny + 1\n")
        self.assertEqual(self.words(chain), ["y = None", "f() at step 3 = None", "x = None"])
        self.assertIn("not certain", chain[-1]["why"])

    def test_keyword_argument(self):
        chain = self.chain("def f(a, b):\n    return a + b\np = None\nq = 1\nf(b=p, a=q)\n")
        self.assertEqual(self.words(chain), ["b = None", "p = None"])

    def test_change_in_place_inside_a_function(self):
        chain = self.chain("def empty(items):\n    items.clear()\ncart = [1]\nempty(cart)\ncart[0]\n")
        self.assertEqual(chain[0]["rest"][0], "4: empty(cart)")
        self.assertIn("while this line ran", chain[0]["why"])
        self.assertEqual(len(chain), 1)

    def test_attribute_change(self):
        chain = self.chain("""\
            class Order:
                def __init__(self, price):
                    self.price = price
                def discount(self, rate):
                    self.price = rate
            order = Order(5)
            order.discount(None)
            order.price + 1
            """)
        self.assertEqual(chain[0]["rest"][0], "5: self.price = rate")

    def test_property_result_is_listed(self):
        chain = self.chain("""\
            class Order:
                @property
                def total(self):
                    return None
            order = Order()
            due = order.total
            due + 1
            """)
        self.assertIn("total() at step 10 = None", chain[0]["rest"])

    def test_loop_that_never_ran_is_not_blamed(self):
        chain = self.chain("x = None\nfor x in []:\n    pass\nx + 1\n")
        self.assertEqual(chain[0]["rest"], ["1: x = None"])

    def test_skipped_walrus_is_not_blamed(self):
        chain = self.chain("x = None\nif False and (x := 5):\n    pass\nx + 1\n")
        self.assertIn("may have been set", chain[0]["why"])
        self.assertEqual(chain[0]["rest"][1:], ["x = None"])

    def test_failed_assignment_is_not_blamed(self):
        chain = self.chain("x = None\ntry:\n    x = int('a')\nexcept ValueError:\n    pass\nx + 1\n")
        self.assertEqual(chain[0]["rest"], ["1: x = None"])

    def test_global_changed_by_a_function(self):
        chain = self.chain("rate = 1\ndef reset():\n    global rate\n    rate = None\nreset()\nrate + 1\n")
        self.assertEqual(chain[0]["rest"], ["4: rate = None"])

    def test_closure_is_reported_as_unseen(self):
        chain = self.chain("def make(n):\n    def add(x):\n        return x + n\n    return add\nmake(None)(1)\n", "n")
        self.assertIn("outside the part", chain[0]["why"])

    def test_several_statements_on_one_line(self):
        chain = self.chain("a = 1; b = None\nb + 1\n")
        self.assertIn("while this line ran", chain[0]["why"])

    def test_statement_over_several_lines(self):
        chain = self.chain("def f(a):\n    return a\nx = None\ny = f(\n    x\n)\ny + 1\n")
        self.assertEqual([link["rest"][0] for link in chain], ["4: y = f(", "2: return a", "4: y = f(", "3: x = None"])

    def test_generator(self):
        chain = self.chain("def numbers():\n    yield 1\n    yield None\nfor n in numbers():\n    n + 1\n")
        self.assertEqual(chain[0]["value"], "n = None")
        self.assertIn("3: yield None", chain[1]["rest"])

    def test_value_older_than_the_recording(self):
        chain = self.chain("x = None\nfor i in range(6000):\n    pass\nx + 1\n")
        self.assertIn("outside the part", chain[0]["why"])


class Attributes(Case):
    """Values inside objects. Every claim about who set one must be true."""

    def first(self, source, variable=""):
        link = self.chain(source, variable)[0]
        return link["value"], link["rest"][0]

    def test_chain_goes_through_the_object_to_the_call_that_made_it(self):
        chain = self.chain("""\
            class Account:
                def __init__(self, owner, balance=None):
                    self.owner = owner
                    self.balance = balance
                def deposit(self, amount):
                    self.balance += amount
            accounts = {"a": Account("Asha", 10)}
            accounts["r"] = Account("Ravi")
            for key in accounts:
                accounts[key].deposit(5)
            """)
        self.assertEqual([link["value"] for link in chain], ["self.balance = None", "balance = None"])
        self.assertEqual([link["rest"][0] for link in chain],
                         ["4: self.balance = balance", '8: accounts["r"] = Account("Ravi")'])

    def test_changed_object_still_leads_to_what_it_was_before(self):
        chain = self.chain("class A: pass\na = A()\na.x = 1\na.y = 2\nb = [a]\nb.z\n", "a")
        self.assertEqual(chain[0]["rest"], ["4: a.y = 2", "a = A('x': 1)"])

    def test_crash_on_setting_an_attribute_starts_at_the_object(self):
        for crash in ("order.total = 5", "order.total += 5", "del order.total", "n = 1; order.total = n"):
            self.assertEqual(self.first(f"order = None\n{crash}\n"), ("order = None", "1: order = None"))
            chain = self.chain(f"order = None\ndef f():\n    {crash}\nf()\n")
            self.assertEqual(chain[0]["value"], "order = None", crash)
        self.assertEqual(self.first("class A: pass\na = A()\na.b = None\na.b.c = 1\n"), ("a.b = None", "3: a.b = None"))

    def test_object_is_no_input_of_an_argument_or_a_new_attribute(self):
        source = "class A: pass\ndef f(x):\n    return x + 1\na = A()\nn = None\na.y = f(n)\n"
        self.assertEqual([link["value"] for link in self.chain(source)], ["x = None", "n = None"])

    def test_objects_of_one_class_are_kept_apart(self):
        source = "class A: pass\na = A()\nb = A()\na.x = None\nb.x = None\n"
        self.assertEqual(self.first(source + "a.x + 1\n"), ("a.x = None", "4: a.x = None"))
        self.assertEqual(self.first(source + "b.x + 1\n"), ("b.x = None", "5: b.x = None"))

    def test_new_object_in_the_memory_of_an_old_one_inherits_nothing(self):
        chain = self.chain("""\
            class A: pass
            for i in range(50):
                a = A()
                if i % 2 == 0:
                    a.x = None
                else:
                    setattr(a, "x", None)
                    a.x == 1
            a = A()
            setattr(a, "x", None)
            a.x + 1
            """)
        self.assertTrue(chain[0]["value"].startswith("a = A("), chain[0])
        self.assertIn("while this line ran", chain[0]["why"])

    def test_change_by_other_means_is_not_credited_to_the_old_line(self):
        for change in ('setattr(a, "x", None)', 'a.__dict__["x"] = None', "vars(a).update(x=None)"):
            value, line = self.first(f"class A: pass\na = A()\na.x = 1\n{change}\na.x + 1\n")
            self.assertEqual((value, line), ("a = A('x': None)", f"4: {change}"))

    def test_change_inside_a_stored_list(self):
        value, line = self.first("class A: pass\na = A()\na.x = []\na.x.append(None)\na.x[0] + 1\n")
        self.assertEqual((value, line), ("a = A('x': [None])", "4: a.x.append(None)"))

    def test_name_that_moves_to_another_object_in_the_same_line(self):
        value, line = self.first("""\
            class Node:
                def __init__(self):
                    self.next = None
            tail = Node()
            tail.next = tail = Node()
            tail.next.value
            """)
        self.assertEqual((value, line), ("tail.next = None", "3: self.next = None"))

    def test_failed_assignment_is_not_credited(self):
        source = ("class A: pass\na = A()\na.x = None\n"
                  "try:\n    a.x = 1 / 0\nexcept ZeroDivisionError:\n    pass\na.x + 1\n")
        self.assertEqual(self.first(source), ("a.x = None", "3: a.x = None"))

    def test_comprehension_name_is_not_the_outer_object(self):
        chain = self.chain("class A: pass\na = A()\na.x = None\nb = A()\nb.x = 1\nys = [a.x for a in [b]]\nys[0].y\n")
        self.assertNotIn("a.x = None", chain[0]["rest"])

    def test_property_and_slots_fall_back_to_the_object(self):
        source = """\
            class A:
                {}
            a = A()
            a.x = None
            a.x + 1
            """
        slots = self.chain(textwrap.dedent(source).format('__slots__ = ("x",)'))
        self.assertTrue(slots[0]["value"].startswith("a = <A"), slots[0])
        prop = self.chain(textwrap.dedent(source).format("x = property(lambda s: None, lambda s, v: None)"))
        self.assertEqual(prop[0]["value"], "a = A()")

    def test_second_name_for_the_same_object(self):
        source = """\
            class A: pass
            a = A()
            a.x = None
            z = a
            z.x = None
            a.x + 1
            """
        self.assertEqual(self.first(source), ("a.x = None", "5: z.x = None"))

    def test_annotation_alone_sets_nothing(self):
        source = "class A: pass\na = A()\na.x = None\na.x: int\na.x + 1\n"
        self.assertEqual(self.first(source), ("a.x = None", "3: a.x = None"))

    def test_object_and_attribute_on_one_line_are_both_offered(self):
        chain = self.chain("class A: pass\na = A()\na.x = 2\ny = (a, a.x)\ny.z\n")
        self.assertEqual(chain[0]["rest"], ["4: y = (a, a.x)", "a = A('x': 2)", "a.x = 2"])

    def test_attribute_of_an_object_that_allows_no_weak_reference(self):
        self.record("error = ValueError()\nerror.x = None\nprint(error.x)\n")
        self.assertEqual((self.process.returncode, self.process.stdout), (0, "None\n"))

    def test_script_code_never_runs_and_objects_still_die_on_time(self):
        self.record("""\
            class A:
                def __getattribute__(self, name):
                    print("get", name)
                    return object.__getattribute__(self, name)
                def __hash__(self): print("hash")
                def __eq__(self, other): print("eq")
                def __del__(self): print("gone")
            a = A()
            a.x = 1
            a.x
            a = None
            print("end")
            """)
        self.assertEqual(self.process.stdout, "get x\ngone\nend\n")


class SourceAnalysis(unittest.TestCase):
    def statement(self, source):
        return statements_by_line(source, "script.py")[1]

    def test_reads_skip_names_private_to_a_comprehension(self):
        self.assertEqual(self.statement("y = [x * k for x in items]").reads, ["k", "items"])

    def test_header_does_not_include_its_body(self):
        self.assertEqual(self.statement("for a in b:\n    c = d").reads, ["b"])

    def test_uncertain_arguments(self):
        def f(x):
            pass
        for call in ("f(*a)", "f(**a)", "f(a) + f(b)", "Base.f(me, a)", "g(a)", "f(a); b = 1"):
            values = {"a": 1.5, "b": 2.5, "me": 3.5}
            self.assertEqual(argument_reads(self.statement(call), f.__code__, values, {"x": values["a"]}), {}, call)
        reads = argument_reads(self.statement("f(a)"), f.__code__, values, {"x": values["a"]})
        self.assertEqual(reads, {"x": ("argument", ("a",))})


class SprintRules(unittest.TestCase):
    def test_line_budget(self):
        process = subprocess.run([sys.executable, "sprint_count.py"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stdout)

    def test_standard_library_only(self):
        files = list(ROOT.glob("*.py"))
        for file in files:
            for node in ast.walk(ast.parse(file.read_text("utf-8"))):
                names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) else []
                for name in names:
                    known = name.split(".")[0] in sys.stdlib_module_names or (ROOT / f"{name}.py") in files
                    self.assertTrue(known, f"{file.name} imports {name}")


if __name__ == "__main__":
    unittest.main()
