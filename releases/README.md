# releases/

Open a pull request that adds a directory here, laid out like any folder in
`examples/`, and the `release-gate` workflow runs the gate on it. A BLOCK fails
the check. A CANARY passes with the traffic split in the job summary.

In a real pipeline your training job writes this directory. The examples are
there so you can see the shape without one.
