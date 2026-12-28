"""Light console entry for Vidovo probe & unified 7-group CLI dispatch."""
import sys


def _vid_ver() -> str:
    try:
        from importlib.metadata import version as _pv
        return _pv("vidovo")
    except Exception:
        from agent360 import __version__ as _v
        return _v


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--version"], ["version"]):
        print(_vid_ver())
        return 0
    from agent360.cli_grammar import preprocess_cli_argv

    early_rc, normalized = preprocess_cli_argv(args)
    if early_rc is not None:
        return early_rc
    from agent360.cli import app
    return app(args=normalized, standalone_mode=False)


if __name__ == "__main__":
    raise SystemExit(main())
