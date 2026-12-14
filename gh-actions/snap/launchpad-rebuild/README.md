# Request a Launchpad snap rebuild

Queues a build of an existing Launchpad recipe with [lp-build-snap](https://snapcraft.io/lp-build-snap).

## Set up the secret

You can obtain a `credentials` file in a bunch of ways, but here we use the same
`lp-build-snap` as an example. Use [`lp-build-snap`](https://snapcraft.io/lp-build-snap)
locally and authenticate to obtain a `credentials` file. For example:

```bash
lp-build-snap --lpname myuser --core-channel edge my-snap
```

Authorize in the browser with a Launchpad account that can request builds for the recipe. Then,
in GitHub, go to **Settings > Secrets and variables > Actions** and paste the contents
of `~/snap/lp-build-snap/current/snap-builds/credentials` into a secret named `LP_CREDENTIALS`.

## Usage

```yaml
name: Rebuild snap on Launchpad
on: workflow_dispatch
permissions: {}

jobs:
  rebuild:
    runs-on: ubuntu-latest
    steps:
      - uses: canonical/desktop-engineering/gh-actions/snap/launchpad-rebuild@main
        with:
          snap-name: my-snap
          credentials: ${{ secrets.LP_CREDENTIALS }}
```

### Inputs

| Input | Description | Default |
| --- | --- | --- |
| `snap-name` | Launchpad snap recipe name. | None (required) |
| `credentials` | Raw Launchpad OAuth credentials file contents. | None (required) |
| `launchpad-owner` | Recipe owner's Launchpad user or team, without `~`. | `desktop-snappers` |
| `arch` | Build architecture; set with `series` to request a single build. | `""` |
| `series` | Ubuntu series; set with `arch`. | `""` |
| `core-channel` | Store channel for core on the builder. | `stable` |
| `snapcraft-channel` | Store channel for Snapcraft on the builder. | `stable` |
| `lp-build-snap-channel` | Store channel for installing `lp-build-snap` on the runner. | `stable` |
| `timeout` | Maximum wait for request submission, in seconds. | `300` |

### Outputs

| Output | Description |
| --- | --- |
| `build-request-url` | Launchpad URL for the build request or individual build. |
