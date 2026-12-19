# luci-app-mu300-battery

An optional LuCI application for the ZTE U30 Air: battery history and telemetry, a charging temperature guard with
a selectable threshold and a release switch, and USB PD / 3 A input controls. It is a separate application from
`luci-app-mu300`'s System > Power page; that page remains unchanged.

The page is under Services > MU300 battery. It uses the image's `mu300-power`, `mu300-usb`, `bq256xx-charger` and
`sc27xx-fgu` interfaces and the `mu300.common` LuCI helpers, so it depends on `luci-app-mu300`.

The accompanying FGU patch restores the U30 Air NTC current/ground-drop compensation that the vendor 5.4 driver had
and the mainline UMP9620 port omitted. It uses the battery node's `sprd,comp-resistance-mohm` and
`sprd,calib-resistance-micro-ohms` values before the voltage-temperature lookup; without it, charging makes the
reported temperature about 2-3 °C low and stopping makes the reading jump. The U30 Air device tree has 11 mΩ and
4850 µΩ respectively.

## Languages

English is the source language. The catalogs are `po/<lang>/mu300battery.po` (Turkish and Simplified Chinese in
this tree, the languages the MU300 image carries); the package compiles them to `mu300battery.<code>.lmo`. The page
and its menu title follow LuCI's selected language automatically. Other LuCI languages fall back to English until a
catalog is added; language codes and names follow `openwrt/luci-languages.tsv` at the repository root.

## Kernel support

The accompanying kernel patches enable the U30 Air charging at up to 3 A (`bq256xx_charger.u30air_3a` on by
default) and let the UMP9620 Type-C port request 5 V / 3 A from a PD source instead of 5 V / 2 A. The 3 A input
button in the page is a fallback for kernels or sources that do not negotiate it; it sets `input_current_limit` to
3 A while the plugin's master switch is on.

The battery guard delegates to `mu300-power` at the default 45 °C threshold. A custom threshold, thermal limit off or
release makes this app take over the charger's `charge_type` and mark `/run/mu300/power/switch-failed`, which also
stops `mu300-power`'s charge-limit handling while it is taking over; turn the app's master switch off to return to
`mu300-power`.

## Dashboard

`luci-app-mu300`'s home view loads the optional include `view/status/include/06_mu300_battery`, which appends the
battery temperature to the dashboard temperature row when the app is installed and enabled.


## Building

Copy this directory to `package/luci-app-mu300-battery` in a compatible OpenWrt buildroot (with
`openwrt/luci-app-mu300` also present, e.g. at `package/luci-app-mu300`) and select
`LuCI -> Applications -> luci-app-mu300-battery`. The package is not part of the default image in this change; it is
an optional application, separate from System > Power.
