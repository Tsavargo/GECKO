import argparse
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path


SOURCE_DIR: Path = Path(__file__).resolve().parent.parent
PACKAGES: tuple[str, ...] = ("scheduler", "awsutil")
LAMBDA_HANDLER_FILE: Path = SOURCE_DIR.joinpath("runtime", "lambda_function.py")
PARTITION_FILE: str = "partition.json"
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc")


def compositeName(index: int) -> str:
    """Creates composite function name from the index"""
    return f"composite-function-{index + 1}"


def routingTable(partition: list[dict], name: str) -> dict[str, list[str]]:
    """Lists the input keys of every other composite function"""
    return {
        compositeName(index): [function["input"] for function in composite["functions"]]
        for index, composite in enumerate(partition) if compositeName(index) != name
    }


def generateComposite(composite: dict, partition: list[dict], name: str, inputDir: Path, compositeDir: Path) -> None:
    """Assembles the deployable source code of the composite function"""

    # Copies the source codes of the atomic functions to the output directory
    for function in composite["functions"]:
        functionName: str = function["name"]
        source: Path = inputDir.joinpath(functionName)
        destination: Path = compositeDir.joinpath(functionName)
        shutil.copytree(source, destination, ignore=IGNORED)
    # Copies the source codes of the GECKO packages to the output directory
    for package in PACKAGES:
        source: Path = SOURCE_DIR.joinpath(package)
        destination: Path = compositeDir.joinpath(package)
        shutil.copytree(source, destination, ignore=IGNORED)

    # Builds and writes the JSON containing the configuration of the composite to the output directory
    config = {"composite": name, "functions": composite["functions"], "routing": routingTable(partition, name)}
    compositeDir.joinpath("config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    # Copies the Lambda's entry point to the output directory
    shutil.copyfile(LAMBDA_HANDLER_FILE, compositeDir.joinpath("lambda_function.py"))


def loadPartition(partitionFile: Path) -> list[dict]:
    """Reads the partition file written by the optimizer"""
    return json.loads(partitionFile.read_text(encoding="utf-8"))


def functionNames(partition: list[dict]) -> list[str]:
    """Lists the names of every atomic function in the partition"""
    return [function["name"] for composite in partition for function in composite["functions"]]


def generateFromDirectory(inputDir: Path, partitionFile: Path, outputDir: Path) -> None:
    """Generates the deployable composite function source codes from the given input directory and partition"""

    partition = loadPartition(partitionFile)
    for name in functionNames(partition):
        if not inputDir.joinpath(name).is_dir():
            raise ValueError(f"{inputDir}: no source directory for {name!r}")

    # Removes only the generated directories, the rest of the output directory is left alone
    shutil.rmtree(outputDir.joinpath("source"), ignore_errors=True)
    shutil.rmtree(outputDir.joinpath("package"), ignore_errors=True)
    outputDir.joinpath("source").mkdir(parents=True)
    outputDir.joinpath("package").mkdir()  # opentofu zips
    outputDir.joinpath(PARTITION_FILE).write_text(json.dumps(partition, indent=2) + "\n", encoding="utf-8")

    for index, composite in enumerate(partition):
        compositeDir = outputDir.joinpath("source", compositeName(index))
        compositeDir.mkdir()
        generateComposite(composite, partition, compositeDir.name, inputDir, compositeDir)
        print(f"Generated '{compositeDir.name}' with {len(composite['functions'])} atomic function(s)")


def findApplicationRoot(archive: zipfile.ZipFile, names: list[str]) -> str:
    """Finds the root of the application: the directory of the archive (at the root or one directory deep) that holds every atomic function"""
    entries = archive.namelist()
    candidates = [""] + sorted({entry.split("/", 1)[0] for entry in entries if "/" in entry})
    for candidate in candidates:
        prefix = f"{candidate}/" if candidate else ""
        if all(any(entry.startswith(f"{prefix}{name}/") for entry in entries) for name in names):
            return candidate
    raise ValueError(f"{archive.filename or 'zip archive'}: the atomic function directories must be at the root of the archive or one directory deep")


def generateFromZip(zipPath: Path, partitionFile: Path, outputDir: Path) -> None:
    """Generates the deployable composite function source codes from ZIP and partition"""

    names = functionNames(loadPartition(partitionFile))
    # Extracts the files from the ZIP of the given application
    with zipfile.ZipFile(zipPath) as archive:
        root = findApplicationRoot(archive, names)
        with tempfile.TemporaryDirectory(prefix="gecko-") as extractDir:
            archive.extractall(extractDir)
            # Gives the path of the extracted application directory to 'generateFromDirectory'
            generateFromDirectory(Path(extractDir).joinpath(root), partitionFile, outputDir)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="generator",
        description="The Generator assembles the composite functions from the partition of the Optimizer and the source codes of the atomic functions"
    )
    parser.add_argument(
        "-p",
        "--partition",
        type=Path,
        required=True,
        help="Path of the partition file written by the optimizer"
    )
    inputGroup = parser.add_mutually_exclusive_group(required=True)
    inputGroup.add_argument(
        "-i",
        "--input",
        type=Path,
        help="Path of the application directory that contains the source code of the atomic functions"
    )
    inputGroup.add_argument(
        "-z",
        "--zip",
        type=Path,
        help="Path of a zip archive with the same content as the application directory (at its root or one directory deep)"
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Root of the output directory (composite sources under <output>/source/, zip packages under <output>/package/)"
    )
    args = parser.parse_args()

    try:
        if args.zip is not None:
            generateFromZip(args.zip, args.partition, args.output)
        else:
            generateFromDirectory(args.input, args.partition, args.output)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"\n{error}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
