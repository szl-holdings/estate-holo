# Estate Holo local publication preflight (proposal only)

Source basis: szl-holdings/estate-holo main
46043354c399a95d4900c4b5a70fd07e8f2649d9. The exact Dockerfile Git blob
b700bad88391b898f8e2f4035e7f860077497387 defines seven literal COPY inputs.
Together with the root Dockerfile and README, the nine fixed payload files
are the entire proposed set. Existing unrelated repo/Space artifacts are not
managed or deleted. Changes to Dockerfile require explicit review and a new
allowlist. A caller cannot supply a path, target, prune, create, visibility,
configuration or multi-asset operation.

The local stdlib proposal reads the exact specified Git commit's blobs using
local Git object inspection, not worktree bytes; no checkout, network, token,
provider, runtime or publication code. A trusted local Git installation and
complete, valid local object database (ODB) are prerequisites; unknown commits
or missing objects fail closed. Lazy fetching/protocols and replace objects
are disabled. Each regular 100644 tracked blob is checked for nonempty size
<=256 KiB before content capture, total <=1 MiB, then hashed. These limits
bound admitted data from a trusted Git ODB; metadata lengths and the actual
stdout length are checked after subprocess capture, not a hard streaming
memory cap on malicious Git/ODB output. Every Git command has an individual
10-second subprocess timeout, not a whole-operation hard deadline. The exact expected HF parent is caller
declared, not independently observed. The domain-separated digest binds the
source commit, parent, target, payload hashes and fixed no-destructive policy.
It is a proposal, not a signature or authorization. All verification flags
remain false, writer admission HOLD. No credential or live inventory access.

## Nonduplicative integration: central writer remains authoritative

Org .github snapshot 852f02a6b4c0d1ee7da1856817e11597a725c995:
- .github/scripts/hf_deploy_from_dockerfile.py (blob
  687cea1960f2f80d501d768a97eab434a795327d) derives a Dockerfile COPY manifest
  with dry-run and optional exact source/parent transaction checks. Use that
  reviewed central implementation for any future writer, not this proposal as
  an upload client. Compare central manifest paths and hashes with this proposal.
- .github/workflows/reusable-hf-deploy.yml (blob
  9458110f446601686f9e00abb8580661fd96b0b1) currently admits only
  SZLHOLDINGS/a11oy publication; estate-holo is not an authorized caller.
- Do not bypass the protected reusable admission via a standalone writer.
  Estate-holo source CI does not publish. Prior vertical-services snapshot is
  a historical derivative, not a writer.

Before any separate authorized publication, establish one protected target
admission in the canonical central workflow; exact live source and HF parent
freshness, writer credential authorization and lock must be independently
verified there. Central transaction requires operation ID, approved manifest,
exact parent CAS and journal; no prune/create/visibility/configuration or other
asset writes. If source or parent changes, stop for re-review, no automatic retry.
Verify exact immutable HF commit and each managed byte independently; actual
build identity and browser/GPU coverage remain separate HOLD (current /healthz
only process liveness). No runtime marker or claim is added by this patch.

## Test
python -B -m unittest discover -s tests -p test_publication_preflight.py -v
python -O -B -m unittest discover -s tests -p test_publication_preflight.py -v

Tests use synthetic local Git repositories with the reviewed Dockerfile;
no actual Space payloads, remote readback or publication. Existing exact-source
static-assets-http.yml adds mandatory normal and optimized preflight unittest
runs, retaining all prior HTTP, inventory, and lifecycle checks. The workflow
has no new provider or publication step; hosted CI remains pending until review.
