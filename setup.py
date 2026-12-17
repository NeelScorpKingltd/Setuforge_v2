"""SetuForge Electronics package configuration.

Install locally with ``pip install -e .``. Runtime secrets are supplied through
environment variables; this file never contains credentials.
"""

from pathlib import Path
from setuptools import find_packages, setup


ROOT = Path(__file__).parent

setup(
    name="setuforge-electronics",
    version="0.1.0",
    description="Evidence-grounded supply-chain recovery workspace.",
    package_dir={"": "codebase"},
    packages=find_packages("codebase"),
    include_package_data=True,
    install_requires=[
        "fastapi>=0.115,<1",
        "uvicorn[standard]>=0.30,<1",
        "pydantic>=2.8,<3",
        "pydantic-settings>=2.4,<3",
        "httpx>=0.27,<1",
        "python-dotenv>=1.0,<2",
        "langgraph>=0.2,<1",
        "supabase>=2.7,<3",
        "pinecone>=5,<7",
        "reportlab>=4.2,<5",
        "pytest>=8,<9",
    ],
    extras_require={
        "dev": ["ruff>=0.6,<1", "mypy>=1.11,<2"],
    },
    python_requires=">=3.10",
)
