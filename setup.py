from setuptools import setup, find_packages

setup(
    name="sermesai",
    version="0.1.0",
    description="SermesAI — 命令行 AI Agent 框架",
    packages=find_packages(include=["sermesai", "sermesai.*"]),
    install_requires=[
        "openai>=1.0",
        "requests>=2.31",
    ],
    entry_points={
        "console_scripts": [
            "sermes=sermesai.cli:main",
        ],
    },
    python_requires=">=3.10",
)