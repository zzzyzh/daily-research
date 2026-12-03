#!/usr/bin/env python3
"""Build the macOS shortcut used to add paper titles below 项目 / Paper."""

import argparse
import plistlib
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path


SHORTCUT_NAME = "Daily Research - Add Paper"


def token(value):
    return {"Value": value, "WFSerializationType": "WFTextTokenAttachment"}


def text_value(value):
    if isinstance(value, str):
        return {"Value": {"string": value}, "WFSerializationType": "WFTextTokenString"}
    return {
        "Value": {"string": "\ufffc", "attachmentsByRange": {"{0, 1}": value["Value"]}},
        "WFSerializationType": "WFTextTokenString",
    }


def build_shortcut():
    actions = []

    def identifier(label):
        # Stable IDs make the unsigned file reproducible and refer only to actions.
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"daily-research/paper-shortcut/{len(actions)}/{label}")).upper()

    def action(name, output_name=None, **parameters):
        if output_name:
            parameters["UUID"] = identifier(name)
        actions.append({
            "WFWorkflowActionIdentifier": "is.workflow.actions." + name,
            "WFWorkflowActionParameters": parameters,
        })
        if output_name:
            return token({"Type": "ActionOutput", "OutputUUID": parameters["UUID"], "OutputName": output_name})

    @contextmanager
    def block(name, **parameters):
        group = identifier(name)
        action(name, GroupingIdentifier=group, WFControlFlowMode=0, **parameters)
        yield
        action(name, GroupingIdentifier=group, WFControlFlowMode=2)

    def condition(variable, operator, **comparison):
        return block("conditional", WFInput={"Type": "Variable", "Variable": variable},
                     WFCondition=operator, **comparison)

    def stop(status):
        action("output", WFOutput=status, WFNoOutputSurfaceBehavior="Do Nothing")

    def property_of(reminder, name):
        return action("properties.reminders", name, WFInput=reminder, WFContentItemPropertyName=name)

    def row(name, **values):
        return {"Property": name, "Operator": 4, "Values": values, "Removable": True}

    title = action("detect.text", "Text", WFInput=token({"Type": "ExtensionInput"}))
    with condition(title, 101):  # has no value
        stop("invalid-title")

    filters = [
        row("List", Enumeration={"Value": "项目", "WFSerializationType": "WFStringSubstitutableState"}),
        row("Title", String=text_value("Paper")),
        row("Is Completed", Bool=False),
    ]
    candidates = action("filter.reminders", "Reminders", WFContentItemFilter={
        "WFSerializationType": "WFContentPredicateTableTemplate",
        "Value": {"WFActionParameterFilterPrefix": 1, "WFContentPredicateBoundedDate": False,
                  "WFActionParameterFilterTemplates": filters},
    })
    count = action("count", "Count", Input=candidates, WFCountType="Items")
    count_text = action("gettext", "Text", WFTextActionText=text_value(count))
    with condition(count_text, 5, WFConditionalActionString="1"):  # is not 1
        stop("parent-unavailable")

    parent = action("getitemfromlist", "Item from List", WFItemSpecifier="First Item", WFInput=candidates)
    with condition(property_of(parent, "Parent Reminder"), 100):  # target must be top-level
        stop("parent-unavailable")

    children = property_of(parent, "Subtasks")
    with block("repeat.each", WFInput=children):
        child = token({"Type": "Variable", "VariableName": "Repeat Item"})
        with condition(property_of(child, "Title"), 4, WFConditionalActionString=text_value(title)):
            stop("existing")

    # When WFParentTask is present, Reminders inherits its list and section.
    created = action("addnewreminder", "New Reminder", WFCalendarItemTitle=text_value(title),
                     WFParentTask=parent, WFAlertEnabled="No Alert")
    with condition(property_of(created, "Title"), 5, WFConditionalActionString=text_value(title)):
        stop("verification-failed")
    actual_parent = property_of(created, "Parent Reminder")
    with condition(actual_parent, 101):
        stop("verification-failed")
    with condition(property_of(actual_parent, "Title"), 5, WFConditionalActionString="Paper"):
        stop("verification-failed")
    with condition(property_of(actual_parent, "List"), 5, WFConditionalActionString="项目"):
        stop("verification-failed")
    stop("created")

    return {"WFWorkflowName": SHORTCUT_NAME, "WFWorkflowClientVersion": "4018.0.4",
            "WFWorkflowMinimumClientVersion": 900, "WFWorkflowMinimumClientVersionString": "900",
            "WFWorkflowIcon": {"WFWorkflowIconStartColor": -2873601, "WFWorkflowIconGlyphNumber": 61704},
            "WFWorkflowTypes": [], "WFWorkflowHasShortcutInputVariables": True,
            "WFWorkflowInputContentItemClasses": ["WFStringContentItem", "WFGenericFileContentItem"],
            "WFWorkflowOutputContentItemClasses": ["WFStringContentItem"], "WFWorkflowActions": actions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="destination .shortcut file")
    parser.add_argument("--unsigned", action="store_true", help="write the inspectable XML without signing")
    args = parser.parse_args()
    workflow = build_shortcut()
    if args.unsigned:
        args.output.write_bytes(plistlib.dumps(workflow, sort_keys=False))
        return
    with tempfile.TemporaryDirectory() as folder:
        unsigned = Path(folder) / f"{SHORTCUT_NAME}.shortcut"
        unsigned.write_bytes(plistlib.dumps(workflow, fmt=plistlib.FMT_BINARY, sort_keys=False))
        subprocess.run(["/usr/bin/shortcuts", "sign", "--mode", "anyone", "--input", str(unsigned),
                        "--output", str(args.output.resolve())], check=True)


if __name__ == "__main__":
    main()
