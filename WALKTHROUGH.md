# Walkthrough

## The idea in one minute

A traceback shows where a program fell over. The mistake is often much earlier. Backstory writes a diary while the
script runs. For each step it notes the variables, and for each variable it notes *which step gave it this value*. To
answer "why?", the page looks up that step, sees what its line read, and asks the same question again.

## Follow one value

Run `python backstory.py tests/trip_test.py`, open the page and read along.

1. Line 42 crashes, because `limit` is `None`.
2. `limit` is a parameter, so its value came from the call. The recorder looked at the call on line 51,
   `money_left(budget, spent)`, and matched `limit` with `budget`.
3. `budget` was set on line 47 by `budget = parse_amount(...)`. The whole right side is one call, so the value is
   exactly what that call gave back. The page follows the call.
4. `parse_amount()` never reached a `return`. Its last step was `if digits:`, so `digits` is the reason.
5. `digits` was made from `text`, and `text` came from `settings["budget"]`.
6. The setting was filled on line 22, in place: `settings[key.strip()] = value`. Backstory stops here and lists what the
   line used. Click `value = ''`, and you are at the empty setting.

## A second value, without a crash

Run `python backstory.py tests/cart_test.py`. The script finishes, but Ravi pays 100 for a cake of 80.

1. The page opens at the last step, because there is no crash to open at. It starts with `ravi_pays`.
2. The line that set it also used `ravi`, and that list holds tea. Click it.
3. The list came from `add_item()`, and inside, `cart` *changed in place* on line 5. No line says `cart = ...` there, so
   the recorder found this by comparing the text of `cart` before and after the line.
4. Before the line, `cart` was already `[('tea', 20)]`. Click that, and the trail ends at the call on line 17: it passed
   the cart in, or left it at its default. The call passes no cart, so it was the default. Python creates `cart=[]`
   once, when it runs the `def` line, so Asha's tea is still in it. This last step is yours: Backstory shows the call,
   and you see that the argument is missing.

## A value inside an object

Methods share values through `self`, so a wrong attribute is often set in one method and used in another. The README has
an example with `self.balance`.

1. When a line such as `self.balance = balance` is done, the recorder stores a note: this object, `balance`, this step.
2. When a later line uses `self.balance`, or `account.balance` outside the class, it looks up the note of that object.
   The name of the variable does not matter, only the object.
3. It uses the note only if the attribute still has the same text. Otherwise something else changed it, for example
   `setattr`, and Backstory follows the whole object instead of blaming the wrong line.

## The files

### `causes.py`: what does a line read and write?

It turns the source code into a tree with Python's `ast` module. It never runs anything.

- `only` picks the nodes of one kind from a list. `name_of` gives `price` for both `price` and `item.price`.
- `own_nodes` collects the parts of one statement. For an `if` or `for` it takes only the header, not the body.
- `paths` gives `item.price` as one name, so that it can be followed separately from `item`.
- `Statement` stores the facts about one statement: the names it reads, the names it writes, and its kind, such as
  `Return`, in `kinds`. `item.price = 5` also uses `item`: if `item` is `None`, this line crashes. `objects` stores
  that. `how` is `set` if the statement surely sets its names, and `changed` if that is not certain.
- In `[item for item in items]`, the name `item` exists only inside the brackets. `private` keeps it apart from a
  variable with the same name. `sure` lists the names that can only mean a variable outside the brackets.
- `statements_by_line` makes a table from line number to statement. Two statements on one line are merged into one that
  has both kinds, and its `direct` is `None`: from then on it is not certain which of them did what.
- `argument_reads` matches the arguments of a call with the parameters of the function. If anything is unclear, such as
  `*args` or two calls to the same function, it returns nothing. It also compares the real values: if `budget` in the
  caller is not the same object as `limit` in the function, the match was wrong. In `[f(n) for n in data]`, `n` exists
  only inside the line, so everything that the line read counts as a possible source.

### `recorder.py`: the diary

`sys.settrace` makes Python call `trace` at every call, line, exception and return.

- `on_call` starts a record for a function call and works out where its arguments came from.
- `on_line` adds a step *before* each line runs. So what a line did becomes visible at the next step.
- `on_exception` remembers where the latest exception first appeared. The page opens there.
- `on_return` hands the result to the calling line, as `parse_amount() at step 26`.
- `locals_of` gives the variables of a running function. At the top level of a script it uses the globals instead,
  because on Python 3.12 the other list can be wrong after a comprehension.
- `observe` compares each variable with its last known text. If the finished line writes that name, the line is the
  origin. If not, `unexplained` decides: an argument, a closure, or a change in place.
- `observe_attribute` does the same for `item.price`, with one note per object. It holds the object by a *weak
  reference*, which does not keep it alive, so the script behaves as it would without Backstory.

### `describe.py`: values as text

Huge values are cut and marked with `…`. Objects from the script are shown by their attributes, without running their
`__repr__`.

### `backstory.py`: run and write

It reads the file, runs it like `python script.py` would, prints the normal traceback and fills the page. The recording
is JSON. If a person runs it in a terminal, it also opens the page in the browser. Every `<` in it is escaped, so a
script that contains `</script>` cannot break the page.

### `page.js`: show

- `make` creates one element of the page. `valueButton` makes a value that you can click.
- `explain` answers "why?" for one value: the step it came from, what that line read, and the next value to follow.
- `showChain` repeats `explain` until there is no single next value, or for 25 links. It also puts the number of each
  link next to its line in the code.
- `show` draws one step.

## Questions a judge may ask

**How is this different from a debugger?** You do not need to run the program again or guess where to stop. You start at
the crash and go backwards.

**How is it different from RewindPy?** RewindPy is a larger tool with the same starting point. Backstory is much
smaller, builds a clickable chain for any recorded value, and puts "I don't know" on the page as a normal answer.

**How do you know that a chain is right?** It uses two sources: the code says what a line can read and write, and the
recording says what really happened. They have to agree. Many tests try to trick it into a false answer, for example
with a loop that never runs, a `next()` that fails, two variables with the same value, or an attribute changed by
`setattr`. And a random check writes thousands of programs and compares every answer with the truth. The truth
comes from a second copy of each program, which writes down for itself where every value came from. The README has the
numbers.

**What does it do when it is not sure?** It lists every possible input, or says that the source is not certain.

**Why is it slow?** Python calls the recorder for every line, and the recorder turns every visible variable into text.
It is a tool for a run that crashes, not for production.

**Why keep only 5,000 steps?** An endless loop would otherwise fill the memory. The end of the run matters most.

**What was the hardest bug?** The first version followed an input if it had the same value as the result. In
`c = a - b` with `5 - 0` it claimed that `c` came from `a` alone. Now it follows a value only if there is one possible
source.

**What did the random check find?** Mistakes that no test by hand had caught, for example:

- On Python 3.12, reading the variables of a script after a comprehension could give wrong values, only because
  Backstory was watching.
- If `a` and `z` are names of the same object, `z.x = None` also sets `a.x`, but the page could still name the older
  line for `a.x`.
- In `y = f(*[None])`, the page could explain the argument by the result of the same call, then the result by the
  argument, and so on for ever. The browser tab would freeze. Now an unclear argument is never followed automatically.

**What did the random check miss?** In `[half(n + bonus) for n in data]`, the page blamed `bonus` for a value that came
from `data`. The check had passed, because its programs never called a function inside a comprehension. Trying everyday
scripts by hand showed the mistake. The check now writes such programs too, and it finds the old mistake. A check can
only find what it tries.

**What would you add next?** Several files, and single entries of a dictionary, such as `prices["tea"]`.
