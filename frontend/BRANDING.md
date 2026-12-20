# Branding (P-22F)

The Deraah brand follows the Figma file "01 — تسجيل الدخول" and "02 — المحادثة" frames.

## Logo: placed at runtime, never committed

The repository is public, so the logo file is **not** in it. The page loads it from
`/branding/logo.svg` at runtime; if the file is missing, the same block shows the text
«درعة · DERAAH» instead.

- **Development server:** copy the file to `frontend/public/branding/logo.svg`. The folder is
  listed in `frontend/.gitignore`, so `git status` stays clean.
- **Built site:** serve the same file at `/branding/logo.svg` from a folder mounted next to the
  built files (for example a read-only volume mounted at `dist/branding/`), not from the build.
- Check with `git check-ignore -v frontend/public/branding/logo.svg` before any commit.

## Font

Cairo 5.3.1 (SIL Open Font License 1.1; licence text in `src/assets/fonts/OFL.txt`), from the
npm package `@fontsource/cairo` (copied, not a dependency): Arabic and Latin subsets, weights
400, 600 and 700, bundled by Vite. Nothing is loaded from a CDN.

## Colours

CSS variables in `src/styles.css`: `--brand` #B4135F, `--brand-dark` #8C0D4A, `--brand-light`
#FCECF3, `--ink` #121214, `--muted` #6B6B73, `--line` #E6E6EB, `--bg` #F9F9FA, `--white`.
Contrast of every text pair used is at least 4.5:1 (lowest: `--muted` on `--bg`, 5.0:1;
white on `--brand`, 6.6:1).
