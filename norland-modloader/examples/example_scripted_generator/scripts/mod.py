"""Example procedural Python mod using ModScriptAPI."""


def apply(api):
    vars_doc = api.read_json("gameplay_variables.json")
    vars_doc["global_map"]["vassal"]["tribute_factor"] = 1.5
    api.write_json("gameplay_variables.json", vars_doc)
    api.log("Updated vassal tribute_factor to 1.5")
