#!/usr/bin/env python3
import json
import argparse
from pathlib import Path

def list_node_params(file_path):
    # Load and parse the JSON file
    data = json.loads(Path(file_path).read_text(encoding='utf-8'))
    
    # Collect all tag-keys in a set
    params = set()
    for node in data:
        tags = node.get('tags')
        if isinstance(tags, dict):
            params.update(tags.keys())
    
    # Print sorted keys
    for key in sorted(params):
        print(key)

def main():
    parser = argparse.ArgumentParser(
        description="List all distinct tag keys in a nodes JSON file"
    )
    parser.add_argument(
        "json_file",
        help="Path to the JSON file (e.g., cafes.json)"
    )
    args = parser.parse_args()
    
    list_node_params(args.json_file)

if __name__ == "__main__":
    main()
