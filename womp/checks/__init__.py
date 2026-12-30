"""All checks. Importing this package registers them, in the order in which they are reported."""

from womp.checks import references, filenames, scripts, dependencies, environment  # noqa: F401, I001
