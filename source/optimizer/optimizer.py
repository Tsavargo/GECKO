import argparse
import json
import math
import sys
from pathlib import Path
from typing import TypedDict

import networkx as nx
from slambuc.alg.app.common import DATA, MEMORY, PLATFORM, RATE, RUNTIME
from slambuc.alg.tree.serial.pseudo import pseudo_ltree_partitioning as partitioning


GRAPH_FILE: str = "graph.graphml"

TIME: str = "time"
NODE_MEMORY: str = "memory"
CRITICAL: str = "critical"
INPUT: str = "input"

NODE_ATTRIBUTES: tuple[str, ...] = (TIME, NODE_MEMORY)
EDGE_ATTRIBUTES: tuple[str, ...] = (RATE, DATA)
PLATFORM_EDGE: dict[str, int] = {RATE: 1, DATA: 1}

# Smallest valid value of the integer attributes
MINIMUM: dict[str, int] = {TIME: 0, NODE_MEMORY: 1, RATE: 0, DATA: 0}

# Smallest and largest memory size of a Lambda function (MB)
LAMBDA_MIN_MEMORY: int = 128
LAMBDA_MAX_MEMORY: int = 10240

# A block: the names of the atomic functions that are deployed as one composite function
Block = list[str]


# The format of partition.json: a list of composite functions
class FunctionEntry(TypedDict):
    name: str
    input: str
    priority: int


class Composite(TypedDict):
    name: str
    memory: int
    functions: list[FunctionEntry]


def isInteger(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def findRoot(graph: nx.DiGraph) -> str:
    """Finds the root function

    :param graph: Graph representation of the application
    :return: Name of the root function
    :raise ValueError: If the graph has more than one root
    """

    root: str = None
    for name, degree in graph.in_degree():
        if degree == 0:
            if root is None:
                root = name
            else:
                raise ValueError(f"{GRAPH_FILE}: more than one root, expected exactly one")
    return root


def loadGraph(graphFile: Path) -> nx.DiGraph:
    """Reads and validates the graph from a GraphML file and validates it

    :param graphFile: Path of the GraphML file representing the calls of the application
    :return: Graph representation of the application
    """

    try:
        graph = nx.read_graphml(graphFile)
    except OSError:
        raise
    except Exception as error:
        raise ValueError(f"{graphFile}: cannot be parsed as GraphML: {error}") from error

    try:
        validateGraph(graph)
    except ValueError as error:
        raise ValueError(f"{graphFile}: {error}") from error

    return graph


def validateGraph(graph: nx.Graph) -> None:
    """Validates the graph representing the application as a call tree

    :param graph: Graph representation of the application
    :raise ValueError: If the graph is not a valid call graph
    """

    # Is directed? No parallel edges?
    if not isinstance(graph, nx.DiGraph) or graph.is_multigraph():
        raise ValueError("the graph must be directed and must not have parallel edges")
    # Any nodes?
    if graph.number_of_nodes() == 0:
        raise ValueError("the graph has no nodes")
    # Is a tree?
    if not nx.is_arborescence(graph):
        raise ValueError("the graph must be a tree (one root, every other function called by exactly one function)")

    inputs: set[str] = set()
    critical: list[str] = []
    for name, attributes in graph.nodes(data=True):
        # Are the inputs are valid and appears exactly once?
        checkInput(name, attributes, inputs)
        # Are the required function attributes are integers?
        checkIntegers(f"{name!r}", attributes, NODE_ATTRIBUTES)
        # Is the function a valid critical leaf?
        if checkCritical(graph, name, attributes):
            critical.append(name)

    # Is there exactly one critical function?
    if len(critical) > 1:
        raise ValueError(f"expected at most one critical node, found {critical}")

    for source, target, attributes in graph.edges(data=True):
        # Are the required call (edge) attributes are integers?
        checkIntegers(f"edge {source!r} -> {target!r}", attributes, EDGE_ATTRIBUTES)


def checkInput(name: str, attributes: dict, inputs: set[str]) -> None:
    """Validates the input keys of the atomic functions

    :param name: Name of the function
    :param attributes: Attributes of the function
    :param inputs: Key of inputs processed by functions
    :raise ValueError: If the function doesn't have input attribute or if an input is processed by more than one function
    """

    input: str = attributes.get(INPUT)
    if not isinstance(attributes.get(INPUT), str) or not input:
        raise ValueError(f"missing {INPUT!r} of node {name!r}")
    if input in inputs:
        raise ValueError(f"input {input!r} is processed by more than one function")
    inputs.add(input)


def checkIntegers(name: str, attributes: dict, keys: tuple[str, ...]) -> None:
    """Validates the given attributes are integers and not below their minimum

    :param name: Name of the function or the edge
    :param attributes: Attributes of the function or the call (edge) between two functions
    :param keys: Tuple of keys that must be integers
    :raise ValueError: If an attribute is not an integer or is below its minimum
    """

    for key in keys:
        if not isInteger(attributes.get(key)):
            raise ValueError(f"{key!r} of {name} must be an integer")
        if attributes.get(key) < MINIMUM[key]:
            raise ValueError(f"{key!r} of {name} must be at least {MINIMUM[key]}")


def checkCritical(graph: nx.DiGraph, name: str, attributes: dict) -> bool:
    """Validates the function marked as critical is a boolean and is a leaf

    :param graph: Graph representation of the application
    :param name: Name of the function
    :param attributes: Attributes of the function
    :return: Boolean representing the function marked as critical or not
    :raise ValueError: If the critical attribute is not a boolean or if not a leaf
    """

    if not isinstance(attributes.get(CRITICAL, False), bool):
        raise ValueError(f"{CRITICAL!r} of node {name!r} must be a boolean")
    if attributes.get(CRITICAL, False) and graph.out_degree(name) != 0:
        raise ValueError(f"critical node {name!r} must be a leaf (the end of the critical path)")
    return attributes.get(CRITICAL, False)


def findCritical(graph: nx.DiGraph) -> str | None:
    """The function that is marked as critical, None if there is none

    :param graph: Graph representation of the application
    :return: Name of the critical leaf function
    """

    for name, attributes in graph.nodes(data=True):
        if attributes.get(CRITICAL, False):
            return name
    return None


def criticalPath(graph: nx.DiGraph) -> list[str]:
    """Finds the shortest path from the root to the critical leaf function

    :param graph: Graph representation of the application
    :return: Path from the root to the critical function as a list, empty if no critical
    """

    critical = findCritical(graph)
    if critical is None:
        return []
    root = findRoot(graph)
    return nx.shortest_path(graph, root, critical)


def checkMemory(graph: nx.DiGraph, memoryLimit: int) -> None:
    """Raises an error if the most memory demanding function does not fit into a composite function alone

    :param graph: Graph representation of the application
    :param memoryLimit: Maximum available memory (megabyte) to a single composite function
    :raises ValueError: If the largest function needs alone more than the maximum available memory
    """

    name, memory = max(graph.nodes(data=NODE_MEMORY), key=lambda node: node[1])
    if memory > memoryLimit:
        raise ValueError(f"no feasible partitioning with memory={memoryLimit}: {name} alone needs {memory} MB")


def numberFunctions(graph: nx.DiGraph) -> dict[str, int]:
    """Maps each function to its BFS order.

    :param graph: Graph representation of the application
    :return: Dictionary mapping each function to its BFS order, starting at 1
    """

    root: str = findRoot(graph)
    order: list[str] = [root]
    for parent, child in nx.bfs_edges(graph, root):
        order.append(child)

    numbers = {}
    for position, node in enumerate(order):
        numbers[node] = position + 1
    return numbers


def buildTree(graph: nx.DiGraph, numbers: dict[str, int]) -> nx.DiGraph:
    """Builds the tree in the format of SLAMBUC

    :param graph: Graph representation of the application
    :param numbers: BFS order mapped to each function's name
    :return: The new networkx DiGraph that SLAMBUC optimization is based on
    """

    tree = nx.DiGraph()

    # SLAMBUC needs a virtual platform node that calls the root once
    tree.add_edge(PLATFORM, 1, **PLATFORM_EDGE)

    for function in numbers:
        # Builds a node representing a function: the node's name is the BFS order
        # Attributes are: TIME and NODE_MEMORY
        tree.add_node(numbers[function], **{RUNTIME: graph.nodes[function].get(TIME), MEMORY: graph.nodes[function].get(NODE_MEMORY)})
    for parent, child, attributes in graph.edges(data=True):
        # Builds an edge representing a call between two functions
        # Attributes are: RATE and DATA
        tree.add_edge(numbers[parent], numbers[child], **{RATE: attributes.get(RATE), DATA: attributes.get(DATA)})

    return tree


def partition(graph: nx.DiGraph, memory: int, latency: float = math.inf, delay: int = 1) -> list[Block]:
    """Partitions the call tree with SLAMBUC and prints its cost and critical path latency estimates.
    The root's block comes first, the others are in BFS order of their head.

    :param graph: Graph representation of the application
    :param memory: Maximum amount of memory (in megabytes) for a composite function
    :param latency: Maximum amount of latency (in milliseconds) for the critical path
    :param delay: Invocation delay (in milliseconds) between composite functions
    :return: The blocks of the partition (function names)
    """

    # Checks if the latency is only defined when a critical function is also given
    path = criticalPath(graph)
    if latency != math.inf and not path:
        raise ValueError(f"{GRAPH_FILE}: the latency limit requires a critical leaf function (a node with '{CRITICAL}' set to true)")
    # Checks if the memory constraint can be met
    checkMemory(graph, memory)

    # Converts the graph to the format of SLAMBUC
    numbers = numberFunctions(graph)
    tree = buildTree(graph, numbers)

    # Without a critical function (no critical path) ignores the latency limit
    criticalLeaf = numbers[path[-1]] if path else None

    # Runs SLAMBUC
    # Every block is a set of node numbers that is deployed as one composite function
    blocks, cost, criticalLatency = partitioning(tree, root=1, M=memory, L=latency, cp_end=criticalLeaf, delay=delay)
    if not blocks:
        # Every function fits on its own, so only the latency limit can rule out all partitionings
        raise ValueError(f"SLAMBUC: no feasible partitioning with memory={memory}, latency={latency}, delay={delay}: the latency limit is too tight")

    # The latency of the critical path is only known if there is a critical path
    estimate = f"critical path latency {criticalLatency} ms" if path else "no critical path"
    print(f"SLAMBUC estimates: cost {cost}, {estimate}")

    # Converts the numbers back to function names, the block of the root (the smallest number) comes first
    nameOf = {number: name for name, number in numbers.items()}
    namedBlocks = []
    for block in sorted(blocks, key=min):
        names = []
        for number in sorted(block):
            names.append(nameOf[number])
        namedBlocks.append(names)
    return namedBlocks


def toComposite(graph: nx.DiGraph, block: Block, position: int, criticalFunctions: list[str]) -> Composite:
    """Describes the composite function of one block: name, memory and functions with their scheduling priority

    :param graph: Graph representation of the application
    :param block: Names of the functions in the block, the head (the function called from outside the block) first
    :param position: Position of the block in the partition, starting at 0
    :param criticalFunctions: Names of the functions on the critical path
    :return: The composite function of the block
    """

    # Depth of every function inside the block, counted from the head (the head has depth 0)
    depths = nx.single_source_shortest_path_length(graph.subgraph(block), block[0])

    functions: list[FunctionEntry] = []
    totalMemory = 0
    for function in block:
        # The critical path functions get the highest priority (0), the others their depth + 1
        if function in criticalFunctions:
            priority = 0
        else:
            priority = depths[function] + 1
        functions.append(FunctionEntry(name=function, input=graph.nodes[function].get(INPUT), priority=priority))
        totalMemory += graph.nodes[function].get(NODE_MEMORY)

    # The memory demand of the composite function: the total memory of its functions, at least the Lambda minimum.
    # The deployer raises it to one full vCPU (opentofu: min_memory) if it is less
    memory = max(LAMBDA_MIN_MEMORY, totalMemory)
    return Composite(name=f"composite-function-{position + 1}", memory=memory, functions=functions)


def toComposites(graph: nx.DiGraph, blocks: list[Block]) -> list[Composite]:
    """Describes the partition as composite functions, one per block

    :param graph: Graph representation of the application
    :param blocks: The blocks of the partition
    :return: The composite functions in the order of the blocks
    """

    criticalFunctions = criticalPath(graph)

    composites: list[Composite] = []
    for position, block in enumerate(blocks):
        composites.append(toComposite(graph, block, position, criticalFunctions))
    return composites


def parseLatency(value: str) -> float:
    """Parses the given latency value from string to float"""
    if value == "inf":
        return math.inf
    latency = int(value)
    if latency <= 0:
        raise argparse.ArgumentTypeError("must be positive or 'inf'")
    return latency


def parseDelay(value: str) -> int:
    """Parses the given invocation delay from string to int"""
    delay = int(value)
    if delay < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return delay


def parseMemory(value: str) -> int:
    """Parses the given memory limit value from string to int

    :param value: The memory limit as string
    :return: The memory limit as int
    :raise: If the memory limit is not between the possible memory values in AWS Lambda
    """

    memory = int(value)
    if not LAMBDA_MIN_MEMORY <= memory <= LAMBDA_MAX_MEMORY:
        raise argparse.ArgumentTypeError(f"must be between {LAMBDA_MIN_MEMORY} and {LAMBDA_MAX_MEMORY}")
    return memory


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="optimizer",
        description="The Optimizer fuses the functions of the call graph into composite functions with SLAMBUC and writes the partition (no source code is involved)"
    )
    parser.add_argument(
        "-g",
        "--graph",
        type=Path,
        required=True,
        help=f"Path of the call graph file ({GRAPH_FILE})"
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("output/partition.json"),
        help="Path of the partition file to write (default: output/partition.json)"
    )
    parser.add_argument(
        "-m",
        "--memory",
        type=parseMemory,
        default=512,
        help="Upper bound in MB of the total memory of the functions in a composite function, which is deployed with that total (default: 512)"
    )
    parser.add_argument(
        "-l",
        "--latency",
        type=parseLatency,
        default=math.inf,
        help="Latency limit in ms for the SLAMBUC optimization, or 'inf' (default: inf)"
    )
    parser.add_argument(
        "-d",
        "--delay",
        type=parseDelay,
        default=1,
        help="Invocation delay between composite functions in ms for the SLAMBUC optimization (default: 1)"
    )
    args = parser.parse_args()

    try:
        # Reads and validates the call graph
        graph = loadGraph(args.graph)

        blocks = partition(graph, args.memory, args.latency, args.delay)
        composites = toComposites(graph, blocks)

        # Writes the partition.json
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(composites, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"\n{error}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
