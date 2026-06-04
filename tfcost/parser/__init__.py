"""Terraform file parser package."""

from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import Resource, build_resource_map

__all__ = ["read_tf_directory", "build_resource_map", "Resource"]