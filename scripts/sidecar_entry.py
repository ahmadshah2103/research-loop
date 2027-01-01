"""PyInstaller entrypoint for the bundled research-loop HTTP sidecar."""

from research_loop.cli import main

raise SystemExit(main())
