"""Errors that labctl reports to the user as plain text."""


class LabError(Exception):
    """Stops a command. One entry per problem, never containing a secret."""

    def __init__(self, *problems: str):
        super().__init__("\n".join(problems))
        self.problems = list(problems)
