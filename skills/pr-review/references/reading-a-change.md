# Reading a change

The same reading serves both modes. What differs is how much of it you report.

1. **What it says it does.** The title, the description, the linked ticket. Note
   every claim that can be checked: "no behaviour change", "same as the other
   services", "tested on".
2. **What it does.** Read the whole diff before commenting on any of it. Then
   read around it: the callers of what changed, the configuration that feeds it,
   the tests that cover it. A change is often wrong in a file it did not touch.
3. **How the repository already does this.** Find the nearest existing example
   of the same kind of thing (another role, another endpoint, another
   migration) and compare. A new pattern next to three examples of the old one
   is the most common thing worth raising, and the easiest to miss when the new
   code is tidy.
4. **What could break.** Defaults, and what happens when nobody passes the
   option. Every host or tenant the change runs on, not only the one in the
   description. Reruns, restarts and reboots. The failure half-way. Secrets in
   logs or diffs.
5. **Check the claims.** Open the cited lines at the cited commit. Count what was
   counted. Run what can be run. Record what you checked and what you could not.

What to leave out: style a formatter owns, renames you would merely have chosen
differently, and anything you cannot explain the cost of.

Other reviews already on the pull request, from people or from bots, are input.
Check a claim before you repeat it, and say so when one of them is wrong.
