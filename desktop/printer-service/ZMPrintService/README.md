# Supplied Identium runtime

These four unmodified vendor files came from the user's SITS-Frontend.zip. SHA-256 hashes and original paths are in VENDOR_MANIFEST.json. This is the working legacy **ZMPrintService**, not the newer **ZMPrinterService** JSON SDK.

The local Windows app uses `127.0.0.1:1808`, opens USB port 255 and sends the same command family as SITS. Keep the matching EXE, DLL, INI and configuration together. Windows .NET Framework 4.5 or newer and the correct printer USB driver are required. The program copies this runtime into its own writable application-data folder before launching it, so service logs are not written under Program Files. Do not run HAL/SITS and Pharma print batches simultaneously against the same printer. Do not start the newer JSON service on this port.

These are vendor binaries supplied for this integration. Their vendor licensing terms still apply; the project does not grant new redistribution rights. No vendor binary has been executed or modified during development here.

In WMS Desktop, open Printer settings, choose the loaded roll and physical DPI, start the service, check USB status, and print one real record. Barcode readability, alignment and EPC read-back require the actual hardware. Browser mode cannot access this native bridge.
