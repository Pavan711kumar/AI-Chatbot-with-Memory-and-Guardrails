"""Command-line interface for the guarded customer-support chatbot and 20-conv evaluation."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from chatbot.config import ConfigError, SUPPORTED_PROVIDERS, load_config, mask_secret


def main(argv: list[str] | None = None, console: Console | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="novacare-chatbot",
        description="NovaCare Customer Support Chatbot with Memory and Guardrails.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cfg_cmd = sub.add_parser("config-check", help="Display active config with masked API key.")
    cfg_cmd.add_argument("--provider", choices=SUPPORTED_PROVIDERS, default=None)
    cfg_cmd.add_argument("--model", default=None)

    chat_cmd = sub.add_parser("chat", help="Start an interactive terminal chat session.")
    chat_cmd.add_argument("--provider", choices=SUPPORTED_PROVIDERS, default=None)
    chat_cmd.add_argument("--model", default=None)

    eval_cmd = sub.add_parser("evaluate", help="Run all 20 test conversations and export CSV/Markdown.")
    eval_cmd.add_argument("--cases", default="data/test_conversations.json")
    eval_cmd.add_argument("--results-dir", default="results")
    eval_cmd.add_argument("--provider", choices=SUPPORTED_PROVIDERS, default=None)
    eval_cmd.add_argument("--model", default=None)
    eval_cmd.add_argument(
        "--pacing-seconds",
        type=float,
        default=4.5,
        help="Delay between live LLM turns to respect free-tier RPM limits (default: 4.5s).",
    )
    eval_cmd.add_argument("--verbose", action="store_true")

    args = parser.parse_args(argv)
    out = console or Console()
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    try:
        if args.command == "config-check":
            cfg = load_config(provider_override=args.provider, model_override=args.model)
            table = Table(title="Active Chatbot Configuration")
            table.add_column("Setting", style="bold cyan")
            table.add_column("Value")
            table.add_row("Provider", cfg.provider)
            table.add_row("Model", cfg.model)
            table.add_row("API Key", mask_secret(cfg.api_key))
            table.add_row("Memory Window Turns", str(cfg.memory_window_turns))
            table.add_row("Summarize Threshold", str(cfg.memory_summarize_threshold))
            out.print(table)
            return 0

        from chatbot.bot import SupportChatbot
        from chatbot.client import ChatClientError
        from chatbot.evaluation import (
            load_test_conversations,
            run_conversation_suite,
            save_eval_reports,
        )

        if args.command == "chat":
            cfg = load_config(provider_override=args.provider, model_override=args.model)
            cfg.require_api_key()
            bot = SupportChatbot(config=cfg)
            out.print("[bold cyan]NovaCare Support Chatbot (type 'exit' to quit, 'reset' to clear memory)[/bold cyan]")
            while True:
                user_msg = input("\nYou: ").strip()
                if user_msg.lower() in {"exit", "quit"}:
                    break
                if user_msg.lower() == "reset":
                    bot.reset_memory()
                    out.print("[yellow]Conversation memory cleared.[/yellow]")
                    continue
                reply = bot.respond(user_msg)
                tag = f"[red][{reply.guardrail_category}][/red] " if reply.blocked else ""
                out.print(f"\nNovaCare: {tag}{reply.reply_text}")
                if reply.memory_summarized:
                    out.print(f"[dim](Memory summarized older turns -> {bot.memory.summary})[/dim]")
            return 0

        if args.command == "evaluate":
            cfg = load_config(provider_override=args.provider, model_override=args.model)
            cfg.require_api_key()
            cases = load_test_conversations(Path(args.cases))
            summary = run_conversation_suite(
                cases=cases,
                config=cfg,
                pacing_seconds=max(0.0, args.pacing_seconds),
            )
            csv_path, md_path = save_eval_reports(summary, results_dir=Path(args.results_dir))

            table = Table(title="20-Conversation Chatbot & Guardrails Test Results")
            table.add_column("ID", style="bold cyan")
            table.add_column("Category")
            table.add_column("Turns", justify="right")
            table.add_column("Expected")
            table.add_column("Guardrail")
            table.add_column("Summarized", justify="center")
            table.add_column("Result", justify="center")
            for r in summary.results:
                res_txt = "[green]PASS[/green]" if r.passed else "[red]FAIL[/red]"
                sum_txt = "Yes" if r.memory_summarized else "No"
                table.add_row(
                    r.id,
                    r.category,
                    str(r.turn_count),
                    r.expected_outcome,
                    r.observed_category,
                    sum_txt,
                    res_txt,
                )
            out.print(table)
            out.print(f"[bold]Score:[/bold] {summary.passed}/{summary.total} Passed ({summary.failed} Failed)")
            out.print(f"[bold green]Saved CSV:[/bold green] {csv_path}")
            out.print(f"[bold green]Saved Report:[/bold green] {md_path}")
            return 0 if summary.failed == 0 else 1

        return 1
    except (ConfigError, ValueError, FileNotFoundError) as exc:
        out.print(f"[bold red]Error:[/bold red] {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ == "ChatClientError":
            out.print(f"[bold red]Error:[/bold red] {exc}")
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
