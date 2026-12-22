"""Describe the changed paths materialized by reviewed Git checkout scopes."""


def in_checkout_scope(name, directories, *, directory=False):
    if not directories:
        return True
    # Cone mode includes files immediately inside each selected directory's ancestors.
    parent = name if directory else name.rpartition("/")[0]
    return (not parent or any(parent == root or parent.startswith(root + "/") or root.startswith(parent + "/")
                              for root in directories))


def checkout_coverage(paths, checks):
    omitted = sorted(path for path in paths if not any(in_checkout_scope(path, check.get("sparseCheckout"))
                                                        for check in checks))
    return {"changedFiles": len(paths), "includedFiles": len(paths) - len(omitted),
            "excludedFiles": len(omitted), "excludedPaths": omitted[:50]}
