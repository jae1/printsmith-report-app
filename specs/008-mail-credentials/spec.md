# Gmail credentials

The report sender and receipt importer must read the Gmail app password from
private runtime configuration. A fresh checkout must work for reports and
offline tests without mailbox access. A missing password must stop a mail
operation before it connects and return a configuration error without the
credential. Preserve protected rules 18, 20 and 21.

Verify both transports with mocks and check the tracked source and bytecode
for the retired credential. Public Git history requires separate remediation.
