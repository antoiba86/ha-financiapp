# Testing

- **Test the shipped function, never a copy.**
- **Check that a new test can fail.** Break the line and see the test go red.
- **Pin the whole message or value.** "Something was raised" lets the wrong error ship.
- **Test both ends of a change:** present before, gone after.
- Check that a list is not empty before you loop over it.
- Money parsing and formatting get property-based tests with `hypothesis`, as round trips.
- A known fault gets `xfail(strict=True)`, never a weaker assertion.
- A missing test dependency fails the run. It never skips.
- Fixtures are invented. Never copy a real extract, not even with values changed.
- `ci/test-mutation.sh` breaks the app in many small ways. At least 80% of the breaks must make a
  test fail. When a function has many breaks that no test catches, add a test. Raise the minimum
  when the score allows it, and never lower it.
- Build the app with the `app` fixture or `new_app`. They skip the work of the start that an empty
  database does not need, because the mutation test repeats it for each break. Call `create_app` only
  to test the start itself.
- Write each page as a function of the module, and only its address in `register`. A page inside
  `register` makes the mutation test run every test for each break.
- `tests/test_docs.py` fails when a document names a file that is gone.
- `e2e/` tests the real image in a browser at 320, 390 and 1280 px, through a stand-in for ingress.
  Each new page gets a test there for its main action and its layout.
- `ci/test-image.sh` tests what unit tests cannot: the real image, its startup, the ingress address
  and data that survives a new container. Emulated amd64 on an ARM Mac crashes at random, so trust
  the CI result for amd64.
