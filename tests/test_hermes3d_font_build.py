"""Keep the pinned Hermes3D root layout independent of remote font downloads."""
from pathlib import Path

OVERLAY = Path(__file__).resolve().parents[1] / "deploy/hermes3d/overlay"


def test_root_layout_uses_existing_css_font_fallbacks() -> None:
    layout = (OVERLAY / "src/app/layout.tsx").read_text(encoding="utf-8")
    assert "next/font/google" not in layout
    assert "Bebas_Neue(" not in layout
    assert "IBM_Plex_Sans(" not in layout
    assert "IBM_Plex_Mono(" not in layout
    assert 'import "./globals.css"' in layout
    assert '<body className="antialiased">' in layout


def test_root_layout_preserves_upstream_application_contract() -> None:
    layout = (OVERLAY / "src/app/layout.tsx").read_text(encoding="utf-8")
    assert 'title: "Hermes3D"' in layout
    assert 'lang="en" suppressHydrationWarning' in layout
    assert "dangerouslySetInnerHTML" in layout
    assert "localStorage.getItem('theme')" in layout
    assert '<main className="h-screen w-screen overflow-hidden bg-background">{children}</main>' in layout
