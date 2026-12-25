# A frozen curriculum for tests

The tests of `tbd.curriculum.promote`, `ladder` and `plan` run against this copy
of the roster files in `curriculum/`, taken from main at ef814d9 (the merge of
PR #132). There are no standings here: each test writes its own. The tests
depend on who is a candidate or a student and on which tier, so they can't use
the live roster: each promotion would break them.

Don't update these files when the real roster changes. Change them only when a
test needs a different starting point, and say so in the test.

The checks that the live roster and standings are valid stay in
`tests/test_curriculum.py` and read `curriculum/` itself.
