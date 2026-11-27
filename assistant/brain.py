from assistant.command_router import CommandRouter, CommandResult

class Assistant:
    """Small orchestration layer; does not initialize speech or AI models."""
    def __init__(self, router: CommandRouter | None = None):
        self.router = router or CommandRouter()

    def handle(self, text: str) -> CommandResult:
        return self.router.route(text)

    def confirm(self) -> CommandResult:
        return self.router.confirm_pending()

    def cancel_pending(self) -> None:
        self.router.clear_pending()
