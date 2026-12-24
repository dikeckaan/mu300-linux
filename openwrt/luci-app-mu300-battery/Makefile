include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-mu300-battery
PKG_VERSION:=0.2.1
PKG_RELEASE:=1
PKG_LICENSE:=MIT
PKG_MAINTAINER:=LittleNineTails
PKGARCH:=all
# po2lmo, built by luci-base for the host
PKG_BUILD_DEPENDS:=luci-base/host

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-mu300-battery
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=MU300 battery telemetry and temperature guard
  DEPENDS:=+luci-base +rpcd +luci-app-mu300
endef

define Package/luci-app-mu300-battery/description
 Battery telemetry, history charts, a custom charging temperature guard and USB PD / 3 A input controls for the
 ZTE U30 Air. It uses the image's mu300-power, mu300-usb and the bq256xx / sc27xx-fgu power supplies. The page
 follows the selected LuCI language.
endef

define Package/luci-app-mu300-battery/conffiles
/etc/mu300/battery.conf
endef

# English is the source language; LuCI names Chinese zh-cn, as luci.mk does (LUCI_LC_ALIAS.zh_Hans).
MU300_BATTERY_LMO_LANG=$(if $(filter zh_Hans,$(1)),zh-cn,$(1))

define Build/Compile
	mkdir -p $(PKG_BUILD_DIR)/lmo
	set -e; $(foreach po,$(wildcard $(CURDIR)/po/*/mu300battery.po),$(STAGING_DIR_HOSTPKG)/bin/po2lmo $(po) $(PKG_BUILD_DIR)/lmo/mu300battery.$(call MU300_BATTERY_LMO_LANG,$(notdir $(patsubst %/,%,$(dir $(po))))).lmo;)
endef

define Package/luci-app-mu300-battery/install
	$(INSTALL_DIR) $(1)/www
	$(CP) ./htdocs/. $(1)/www/
	$(CP) ./root/. $(1)/
	$(INSTALL_DIR) $(1)/usr/lib/lua/luci/i18n
	find $(PKG_BUILD_DIR)/lmo -name 'mu300battery.*.lmo' -exec $(CP) {} $(1)/usr/lib/lua/luci/i18n/ \;
	chmod 0755 $(1)/etc/init.d/mu300-battery $(1)/usr/libexec/mu300-battery $(1)/usr/libexec/rpcd/mu300battery
endef

define Package/luci-app-mu300-battery/postinst
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	/etc/init.d/mu300-battery enable 2>/dev/null || true
	/etc/init.d/mu300-battery start 2>/dev/null || true
	rm -f /tmp/luci-indexcache /tmp/luci-modulecache/* 2>/dev/null
	/etc/init.d/rpcd restart 2>/dev/null || true
}
exit 0
endef

define Package/luci-app-mu300-battery/postrm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	if [ "$$1" = remove ]; then
		/etc/init.d/mu300-battery stop 2>/dev/null || true
		/etc/init.d/mu300-battery disable 2>/dev/null || true
	fi
	rm -f /tmp/luci-indexcache /tmp/luci-modulecache/* 2>/dev/null
	/etc/init.d/rpcd restart 2>/dev/null || true
}
exit 0
endef

$(eval $(call BuildPackage,luci-app-mu300-battery))
