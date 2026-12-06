from pathlib import Path
import sys
import grpc_tools
from grpc_tools import protoc

root = Path(__file__).resolve().parents[1]
proto_root = root / "proto"
files = sorted(proto_root.rglob("*.proto"))
if not files:
    sys.exit("No contract files found.")
for path in files:
    if not path.read_text().strip():
        sys.exit(f"Empty contract: {path}")
build = root / "build"
build.mkdir(exist_ok=True)
result = protoc.main([
    "protoc", f"-I{proto_root}",
    f"-I{Path(grpc_tools.__file__).parent / '_proto'}",
    f"--descriptor_set_out={build / 'forge-contracts.pb'}",
    "--include_imports",
    *[str(p.relative_to(proto_root)) for p in files],
])
if result:
    sys.exit(result)
print(f"Successfully validated {len(files)} contract files.")
