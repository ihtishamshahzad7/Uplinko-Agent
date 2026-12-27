# SNMP vendor profiles

Each JSON file adds vendor values to the standard ones (system, IF-MIB, IP, Q-BRIDGE, LLDP, HOST-RESOURCES).
A profile is used if the device's `sysObjectID` starts with one of its `sys_object_id` prefixes, or if it is
selected on the device. To support another vendor, add a file here and run the upgrade script.

    {
      "name": "Shown in the web page",
      "sys_object_id": ["1.3.6.1.4.1.99999"],
      "source": "Which MIB the numbers come from",
      "scalars": {"os_version": {"oid": "1.3.6.1.4.1.99999.1.0"}},
      "tables":  {"cpu_load": {"oid": "1.3.6.1.4.1.99999.2.1.3", "reduce": "max"}},
      "cdp": false
    }

Names with a meaning: `os_version`, `cpu_load` (%), `memory_used_pct`, or `memory_used` with `memory_free`,
`temperature` (degrees C). Every other name is shown as an extra value. `scale` multiplies a number.
`reduce` is `max`, `avg`, `sum`, `count`, `first` or `count=N` (rows whose value is N).
Values are only read. A profile cannot write.
