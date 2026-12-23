### Embedder model download in CI — 2026-12-23
- Branch `fix/e2e-model-cache` from `main`. The optional e2e job (and at times the required
  embedder-image job) failed while the image build downloaded the embedding model (about 0.7 GB
  from Hugging Face, one request per file, no second attempt).
- The model was already fetched at build time, at the revision pinned in `embedder/model.lock`,
  and verified file by file (SHA-256); nothing is fetched at test or run time. Unchanged.
- `scripts/embedder/fetch_model.py`: a failed download is tried again (4 attempts, growing
  pause, no partial file left); a file already in the destination or in an optional cache
  directory is used only when its SHA-256 matches the lock.
- `Dockerfile.embedder`: an empty stage `model` is mounted as the cache; a build may replace it
  (`--build-context model=<directory>`). A plain `docker build` or `docker compose build` works
  as before and downloads.
- CI (`e2e`, `embedder-image`): `actions/cache` (pinned by commit) keeps the model files, keyed
  on the hash of `embedder/model.lock`; a step fetches what is missing on the runner, and the
  build takes the files from there. The cache is not trusted: the runner step and the build both
  verify every file, so a wrong cache costs a download, never a wrong file. This is the one
  cache in the workflow; the dependency caches stay off.
- Tests: `tests/unit/test_fetch_model.py` (cache hit, wrong cache, retries, final failure,
  checksum mismatch; no network).
- Not verified locally: the image build with the cache (it runs in CI).
