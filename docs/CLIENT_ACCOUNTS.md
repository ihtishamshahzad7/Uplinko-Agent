# Client accounts

One server, one address, many clients. A client account is a separate workspace with its own sign-ins.

## For the administrator

1. **Client accounts, Create client account.** Enter a name and a username. Leave the password empty to generate one. It is shown once; the client must change it at the first sign-in.
2. Give the client the address, for example `https://SERVER-IP:8443`, the username and the password. Nothing needs to be installed.
3. When the client enters the management addresses of its devices, the account shows a request. Check that the addresses really belong to this client, then approve them. Until then no device is contacted.

| Action | Sign-in | Monitoring and reminders | Data |
|---|---|---|---|
| Suspend | refused, open sessions end | continue | kept |
| Disable | refused, open sessions end | stop | kept |
| Delete (only a disabled account, name must be typed) | gone | stop | deleted; only a backup can bring it back |

You can add more sign-ins to one account, block a single one, reset passwords, choose what the client may do, and limit the number of devices and the document storage. Your internal notes are never shown to the client.

As the administrator you can open every workspace. Saved assistant chats are visible only to the person who had them. Stored secrets cannot be viewed, not by you either. If a client lost the phone for two-factor sign-in, use **Reset two-factor** next to the sign-in.

## For the client

| Page | Use |
|---|---|
| Our account | Contact information, saving of assistant chats |
| Networks | Management addresses to be approved; several networks if needed |
| Customers and branches | Locations with their primary and backup path |
| By voice, From Excel | Fast ways to enter the same information |
| Devices, WireGuard, LANs, VLANs, services | Inventory; interfaces can be entered by hand if a device cannot be read |
| Incidents, Reminders, Notes and documents | What happened, what is due, what is worth keeping |
| Secrets | WireGuard keys and passwords, encrypted |
| Ask the agent | Questions about the client's own records |

Every form has *Own fields* for information without a place of its own. The overview lists information that is still missing.

The server keeps monitoring and watching reminders when the client's computer is off. Due reminders appear as a number in the menu at the next sign-in; an open one is repeated once a day. There is no e-mail or SMS.

Keys and passwords belong under *Secrets* only. The other forms refuse text that looks like a WireGuard key.
