# Backstory

**Your Python script crashed, or gave a wrong answer. Backstory shows you where the bad value came from.**

Python tells you *where* a script crashed: "line 42, `limit` is `None`". The mistake is usually somewhere earlier, and
people find it by adding `print()` everywhere. Run the script with Backstory instead, and a page opens with the trail:
`limit` was empty because `budget` was empty, and that was empty because a setting had no value.

Code Olympics Winter 2026, **Sprint** lane: 300 counted lines, Python standard library only.

Live demo: [a crash](https://harini-vm.github.io/code-olympics/) and [a wrong total without a crash](https://harini-vm.github.io/code-olympics/cart.html)

![The page for a crash. Yellow numbers in the code mark each step of the trail back to the cause.](docs/page.png)

## Try it

You need Python 3.11 or newer. There is nothing to install. Tested on Python 3.11 and 3.12 (Windows) and 3.14 (Linux).

### A crash

```
python backstory.py tests/trip_test.py
```

The sample script crashes, and Backstory writes `trip_test.backstory.html` to the current folder. Run from a terminal,
it also opens the page in your browser.

The traceback blames line 42, `return limit - spent`. Nothing is wrong there. The page shows the real story:

1. `limit` is `None`, because line 51 passed in `budget`
2. `budget` is `None`, because line 47 stored what `parse_amount()` gave back
3. `parse_amount()` gave back `None`, because it ended at `if digits:` without a `return`
4. `digits` is `''`, because the `budget` setting is empty

### A wrong answer without a crash

```
python backstory.py tests/cart_test.py
```

Ravi bought one cake for 80, and the script says that he pays 100. There is no error and no traceback. The page starts
at the end of the script:

1. `ravi_pays` is 100, and the line used `ravi = [('tea', 20), ('cake', 80)]`. Ravi never bought tea. Click that value.
2. It came from `add_item()`, which changed its `cart` on line 5. Before that line, `cart` was already `[('tea', 20)]`.
   Click that one too.
3. The trail ends at the call on line 17, `add_item("cake", 80)`: it passed the cart in, or left it at its default. This
   call passes no cart, so the tea was already in the default.

That is the mistake. Python creates the default `cart=[]` only once, so both customers share one cart, and Asha's tea is
still in it.

### A value inside an object

```python
class Account:
    def __init__(self, owner, balance=None):
        self.owner = owner
        self.balance = balance

    def deposit(self, amount):
        self.balance += amount

account = Account("Ravi")
account.deposit(5)
```

This crashes inside `deposit()`. The page follows the attribute out of that function, to the place that set it:

1. `self.balance` is `None`, because `self.balance = balance` set it when the object was made
2. `balance` is `None`, because `Account("Ravi")` passed it in, or left it at its default

### Your own script

```
python backstory.py your_script.py its arguments
```

On the page:

- Click any value to see where it came from.
- Drag the slider, or use the left and right arrow keys, to go back and forward in time.
- Click a yellow line in the chain to jump to that moment.
- The yellow numbers in the code show the same chain: 1 is the line behind the first link, and so on.

**A recording contains your script and its values, which can include passwords or personal data. Check a page before you
share it.** The page itself makes no network requests.

## It does not guess

Backstory follows a value by itself only when the line leaves one possible source. Otherwise it stops and says so:

- A line read several values: it lists them all, and you pick one.
- A list, dictionary or object changed in place: it names the line and shows what that line used.
- `f(*values)`, or a function called by library code: it says that the source is not certain, lists what the line
  used, and follows nothing by itself.
- An attribute was set in a way that the code does not show, such as `setattr`: it follows the whole object instead.
- The value came from a closure, or from before the recording starts: it says that it did not see it.

**This was checked with random programs.** `tests/test_random_programs.py` writes programs with loops, functions,
objects, errors and comprehensions. Each one runs twice: under Backstory, and as a copy that writes down for itself
which step set each variable. Then every answer that the page can give is compared with that truth:

```
python tests/test_random_programs.py 5000 1800000
```

The last run used 10,000 new programs, 5,000 on Python 3.12 and 5,000 on Python 3.11 (there with the start number
1900000). Result: 832,846 answers, 0 false. Another 18 answers fell under a known limit, where an equal value was set
again (see [Limits](#limits)). 2 programs could be compared only in part, because Python reported one of their lines
twice.

The check was worth it: in an earlier version (commit `b6b5d3b`), 127 of the first 200 programs had a false answer on
Python 3.12, and 45 on Python 3.11. The tests written by hand had missed them. The check itself also had a gap: it never
called a function inside a comprehension. Trying everyday scripts by hand showed a false answer there. Now the check
covers that too, and with it 28 of 400 programs had failed on Python 3.12 (commit `ea33d00`). It can only find
mistakes in the kinds of code that it writes, so it is strong evidence and not a proof.

## Run the tests

```
python -m unittest discover tests
python sprint_count.py
```

This also checks 150 random programs. The tests that check cause chains run the page's real JavaScript in Node.js.
Without Node.js they are skipped, and the others still run.

## How it works

| File | Job |
| --- | --- |
| `recorder.py` | **Record.** Python calls it before each line (`sys.settrace`). It notes every variable and the step that set it. |
| `causes.py` | **Trace back.** Reads the source with `ast` to learn which names each statement reads and writes. |
| `describe.py` | Turns any value into short text. |
| `backstory.py` | Runs the script and writes the page. |
| `page.html`, `page.js` | **Show.** The slider and the chain of sources. |

[WALKTHROUGH.md](WALKTHROUGH.md) explains each part in plain language.

Main decisions:

- **Record during the run, explain afterwards.** Each variable only stores the step that produced it. The chain is
  built in the browser by going from step to step.
- **Never call the script's own `__repr__`.** It could crash, be slow or change the program.
- **Follow an attribute only if its line is certain.** The recorder notes which line set `item.price`, separately for
  each object. If the value is different later, something else changed it, and the note is not used.
- **Keep the last 5,000 steps.** The crash is at the end, and the page stays small. An endless loop cannot fill the
  memory: press Ctrl+C, and the page shows its last steps.
- **Put everything in one file.** You can mail a page or attach it to a bug report.

## Limits

- It records one file. Calls into other modules count as part of the line that made them.
- It records only the main thread.
- It is slow. A script with many loops (120,000 steps) took about 2 seconds instead of 0.05, about 40 times longer. More
  variables make it slower still. The first sample took 0.12 instead of 0.05 seconds. (Windows 11, Python 3.12, median
  of 5 runs.)
- It follows `item.price`, but not longer paths such as `shop.item.price`, or single entries such as `prices["tea"]`.
  For those it follows `shop.item` or `prices`. Objects with `__slots__` and properties count as a whole too.
- It notices changes by comparing text. A change inside the hidden part of a shortened value (marked with `…`) goes
  unnoticed, and so does anything that sets an equal value again in a way that the line does not show, such as
  `setattr`, `o.x, o = value, o`, or `o.x = value; o = 0`.
- Several statements on one line cannot be told apart, so the page says that the value "may have been set" there. The
  same goes for a line with `:=`, which Python can skip. Nothing is followed automatically from such lines.
- If a function uses a global variable and also a comprehension with a loop variable of the same name, the global is not
  shown in that function.
- It expects methods to call their first parameter `self` or `cls`.
- A chain stops after 25 links, for example in an endless recursion. Click the last value to go on.
- The page opens at a `None` if the line used one, and otherwise at the first value. That is only a starting point:
  click another value if it is not the one you want.

## What is new here, and what is not

Going back in time through a Python program is not a new idea, and neither is asking a debugger "why":

- [RewindPy](https://github.com/LIRuixuan0407/rewindpy) is the closest. It also writes an HTML report after a crash and
  has ways to find the origin of a value. It does more than Backstory, including several files and pytest.
- [Cyberbrain](https://github.com/laike9m/Cyberbrain) traces the sources of each variable in one function, in VS Code.
- [Rewind](https://github.com/airportyh/cpython) is a time-travel debugger built on a changed version of CPython.
- [Python Tutor](https://pythontutor.com) steps back and forth through small programs.
- The Whyline, by Amy Ko and Brad Myers, introduced debugging by asking "why" questions.

Backstory's own contribution is the combination: a clickable chain for any recorded value, through arguments, return
values, missing returns and attributes of objects, that says when it does not know, in 300 lines without dependencies.

No code was copied from these projects.

## How AI was used

I used Claude Code to research existing tools, explore possible approaches, and assist with the design and implementation. I actively contributed to shaping the idea, refining the design, reviewing the code and tests, suggesting improvements, and ensuring the final result met the intended requirements.

## About the line count

`sprint_count.py` is the organisers' counter, unchanged. The files in `tests/` are free under the rules.
`tests/trip_test.py` (40 lines) and `tests/cart_test.py` (12 lines) are the samples above. The tests run them as
input, and they are no part of the tool. They are named `*_test` because on Windows the counter does not recognise a
`tests/` folder by itself.

The live demo is on the `gh-pages` branch. Both pages are the unedited output of the commands at the top.
