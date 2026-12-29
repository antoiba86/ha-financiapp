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
- `ci/test-image.sh` tests what unit tests cannot: the real image, its startup, the ingress address
  and data that survives a new container. Emulated amd64 on an ARM Mac crashes at random, so trust
  the CI result for amd64.
