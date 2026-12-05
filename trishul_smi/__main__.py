"""Enables ``python -m trishul_smi`` as an alternative to the
``trishul-smi`` console script entry point.
"""

from trishul_smi.cli.entrypoint import main

if __name__ == "__main__":
    main()
