# Hermes3D font build recovery

The pinned Hermes3D revision uses Next.js 16.1.7 and loads Bebas Neue,
IBM Plex Sans and IBM Plex Mono through next/font/google in src/app/layout.tsx.
A reported Termux/proot build fails on extensionless Google font URLs with
`next/font/google queries have exactly one entry` and an internal Turbopack
module resolution error. See https://github.com/vercel/next.js/issues/99114.

The Trading Room overlay now provides a root layout based on the same pinned
upstream file, retaining metadata, theme initialization, hydration behavior,
global CSS and application wrapper. It removes remote font loader calls and
uses the existing global CSS variables/fallback stacks (display/sans/mono).
Typography may differ if the original fonts are not installed locally.
No Google font download is required by this layout during build. Other build
dependencies still need network access. No font binaries or dependency
upgrades, no changes to the launcher, API, trading, research ledger,
Phase 5.7.7 code pins or registered Phase 5.7.8 evaluator.

After CI and merge, from Termux:

```bash
cd ~/AI_trading_BTC
git pull --ff-only
bash scripts/btc-stack.sh status
bash scripts/btc-stack.sh office-rebuild
bash scripts/btc-stack.sh status
ps -ef | grep -E '[p]hase577|[p]hase578'
```

The existing office-rebuild stages and builds before stopping the old office;
do not stop the entire stack or manually delete either runtime. If the build
fails, inspect logs/status before retrying. No freeze or registration reset.
Actual Android/proot runtime verification is required after CI.
