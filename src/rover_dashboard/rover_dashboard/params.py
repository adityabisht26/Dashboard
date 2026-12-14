"""Node parameters from one table: declared with their meaning, checked against their limits at start and
again on every change while the node runs.

A table maps a name to (default, lowest, highest, meaning). Numbers are range-checked; for a list every
element is. A default that is a `Parameter.Type` declares a parameter without a value (None until set).
"""
import array

from rcl_interfaces.msg import ParameterDescriptor, SetParametersResult
from rclpy.exceptions import ParameterUninitializedException
from rclpy.parameter import Parameter


def plain(value):
    return list(value) if isinstance(value, (list, tuple, array.array)) else value


def range_problems(table, values):
    """Why `values` cannot be used: one sentence per fault, empty when all is well."""
    problems = []
    for name, (default, low, high, _) in table.items():
        value = values.get(name)
        if value is None:
            continue
        wanted = type(default) if not isinstance(default, Parameter.Type) else None
        if wanted is bool and not isinstance(value, bool):
            problems.append('%s: %r is not true or false' % (name, value))
        elif wanted in (int, float) and (isinstance(value, bool) or not isinstance(value, (int, float))):
            problems.append('%s: %r is not a number' % (name, value))
        elif low is not None:
            for item in (value if isinstance(value, list) else [value]):
                if isinstance(item, bool) or not isinstance(item, (int, float)) or not low <= item <= high:
                    problems.append('%s: %r is outside %g .. %g' % (name, item, low, high))
                    break
    return problems


class Settings:
    """The current values of a table of parameters on a node. `check(values)` may add faults that concern
    several parameters at once."""

    def __init__(self, node, table, check=None, fixed=()):
        self.table, self.check, self.node = dict(table), check, node
        for name, (default, _, _, text) in self.table.items():
            descriptor = ParameterDescriptor(description=text, read_only=name in fixed)
            node.declare_parameter(name, default, descriptor)
        self.values = {name: self._read(name) for name in self.table}
        problems = self.problems(self.values)
        if problems:
            raise ValueError('%s parameters: %s' % (node.get_name(), '; '.join(problems)))
        node.add_on_set_parameters_callback(self.on_set)

    def _read(self, name):
        try:
            return plain(self.node.get_parameter(name).value)
        except ParameterUninitializedException:
            return None

    def problems(self, values):
        return range_problems(self.table, values) + (self.check(values) if self.check else [])

    def on_set(self, parameters):
        """Accept a change only if the complete set is still usable."""
        wanted = dict(self.values)
        for parameter in parameters:
            if parameter.name in wanted:
                wanted[parameter.name] = plain(parameter.value)
        problems = self.problems(wanted)
        if problems:
            return SetParametersResult(successful=False, reason='; '.join(problems))
        self.values = wanted
        return SetParametersResult(successful=True)

    def __getitem__(self, name):
        return self.values[name]
