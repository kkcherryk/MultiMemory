class RecordNotFoundError(LookupError):
    """No such row in this workspace. Rows of other workspaces look exactly the same: missing."""
