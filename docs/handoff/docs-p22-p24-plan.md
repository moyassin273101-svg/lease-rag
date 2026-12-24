### Plan for P-22 to P-24 and the OCR spike — 2026-12-23
- Branch `docs/p22-p24-plan` from `main`. Documents only; nothing is built.
- `docs/design/p22-p24-plan.md`: one design document for Architect review, from the project
  lead's requirements of 2026-12-23: P-22 showroom name from the file name; P-23 administrator
  and reader views of contracts and a city-scoped `contract:upload` permission with a secured
  upload path; P-24 owner-only chat archive with a 90-day purge and an access re-check at
  reopening; a plan for an OCR spike (open-source only, licenses to be verified, recommend, do
  not integrate). Each part: schema, permissions and RLS, API, threats, tests, open questions.
- Open questions recorded as OPEN-27 (P-22), OPEN-28 (P-23), OPEN-29 (P-24).
- The OCR licenses in the plan are from memory and marked unverified; verifying them is part
  of the spike. The spike needs approval to download the candidates' packages and models.
- Queue unchanged: #64 (e2e model cache), then P-21, before any of this.
- Decided 2026-12-23 (project lead and Architect): every question of OPEN-27, OPEN-28 and
  OPEN-29, and the last P-21 question (only administrators do the first confirmation). Recorded
  in the security document and in both plans. The OCR spike is approved. Build order after #64:
  P-21, P-22, P-23, P-24.
- New finding F-140: ClamAV in a separate container before real data (go-live blocker, OPEN-28 (5)).
