# Hardware-enablement config deltas, applied after fdsdk-config.sh.
# Based on the 2026-09-01 Fedora config audit of kernel-core 7.1.8-200.fc44.
# Hardware categories:
# VM-guest storage/net, homelab HBAs, laptop camera/audio/input completion.
# Local deltas beyond the port: TUXEDO/Uniwill, Hyper-V storvsc/keyboard.
# Uses config-utils.sh enable/module so every option lands in
# expected-configs and the post-olddefconfig gate verifies it survived.

# Use upstream TUXEDO/Uniwill support; conflicting vendor modules are deferred.
if has X86; then
    enable X86_PLATFORM_DRIVERS_UNIWILL
    module UNIWILL_LAPTOP
    module TUXEDO_NB04_WMI_AB
fi

# IPU7 lives in drivers/staging/media; these open the menu (they build
# nothing by themselves, staging drivers still need explicit enables).
enable STAGING
enable STAGING_MEDIA

# The power/GPIO half of the Intel IPU camera stack (audit found IPU6 shipped
# without it, so laptop MIPI webcams could not probe). Lives outside the
# audit's bucket regexes, hence listed here explicitly.
module INTEL_SKL_INT3472

enable ATH10K_DEBUGFS
module ATH10K_SDIO
enable FUSION
module FUSION_CTL
enable FUSION_LOGGING
# FUSION_MAX_SGE=128 skipped: int tunable already at upstream default
module FUSION_SAS
module FUSION_SPI
module HID_APPLE
enable HID_BPF
module HID_CHICONY
module HID_GOODIX_SPI
enable HID_HAPTIC
module HID_ITE
module HID_MICROSOFT
module HID_RAZER
module HID_SENSOR_PROX
# Complete the Hyper-V guest set: fdsdk carries net/balloon/mouse only,
# so Gen2 guests had no virtual disk (storvsc) or keyboard driver.
module HYPERV_KEYBOARD
module HYPERV_STORAGE
module HYPERV_VSOCKETS
# Host-to-guest file copy.
if has X86; then
    module UIO_HV_GENERIC
fi
module MEGARAID_MAILBOX
module MEGARAID_MM
enable MEGARAID_NEWGEN
module MEGARAID_SAS
module MT7663S
module PATA_ACPI
module PATA_ALI
module PATA_ARTOP
module PATA_ATIIXP
module PATA_ATP867X
module PATA_CMD64X
module PATA_HPT366
module PATA_HPT37X
module PATA_HPT3X2N
module PATA_HPT3X3
module PATA_IT8213
module PATA_IT821X
module PATA_JMICRON
module PATA_MARVELL
module PATA_NETCELL
module PATA_NINJA32
module PATA_PCMCIA
module PATA_PDC2027X
module PATA_PDC_OLD
module PATA_SERVERWORKS
module PATA_SIL680
module PATA_SIS
module PATA_VIA
enable RTL8XXXU_UNTESTED
module RTW89_8852AU
module RTW89_8852CU
module SATA_AHCI_PLATFORM
# Optical live media needs a partition-scanned loop device, even on
# configurations whose defconfig has no loopback block driver.
module BLK_DEV_LOOP
module SATA_MV
module SATA_NV
module SATA_PROMISE
module SATA_SIL24
module SATA_SIL
module SATA_SIS
module SATA_ULI
module SATA_VIA
module SCSI_3W_9XXX
module SCSI_3W_SAS
module SCSI_AACRAID
module SCSI_AIC79XX
module SCSI_AIC7XXX
module SCSI_AM53C974
module SCSI_ARCMSR
module SCSI_BUSLOGIC
module SCSI_ESAS2R
module SCSI_HPSA
module SCSI_ISCI
# SCSI_MPT2SAS_MAX_SGE=128 skipped: int tunable already at upstream default
module SCSI_MPT3SAS
# SCSI_MPT3SAS_MAX_SGE=128 skipped: int tunable already at upstream default
module SCSI_MVSAS
module SCSI_PM8001
module SCSI_SMARTPQI
module SCSI_STEX
module SENSORS_ASUS_ROG_RYUJIN
module SENSORS_GIGABYTE_WATERFORCE
module SENSORS_NZXT_KRAKEN2
module SENSORS_NZXT_KRAKEN3
module SENSORS_NZXT_SMART2
module SENSORS_SURFACE_FAN
module SENSORS_SURFACE_TEMP
module SENSORS_YOGAFAN
module SND_AMD_ASOC_ACP63
module SND_AMD_ASOC_REMBRANDT
module SND_AMD_ASOC_RENOIR
module SND_HDA_CODEC_CM9825
module SND_HDA_CODEC_SENARYTECH
enable SND_HDA_INTEL_HDMI_SILENT_STREAM
module SND_HDA_SCODEC_TAS2781_SPI
enable SND_SEQ_UMP
module SND_SEQ_UMP_CLIENT
module SND_SOC_AMD_ACP_PCI
module SND_SOC_SOF_AMD_ACP70
module SND_SOC_SOF_AMD_RENOIR
module SND_UMP
enable SND_UMP_LEGACY_RAWMIDI
enable SND_USB_AUDIO_MIDI_V2
module TOUCHSCREEN_CHIPONE_ICN8505
enable TOUCHSCREEN_DMI
module TOUCHSCREEN_ELAN
module USB_XEN_HCD
module VBOXSF_FS
module VIDEO_HI846
module VIDEO_HI847
module VIDEO_IMX208
module VIDEO_IMX319
module VIDEO_IMX355
module VIDEO_INTEL_IPU7
module VIDEO_OG01A1B
module VIDEO_OV02C10
module VIDEO_OV02E10
module VIDEO_OV08D10
module VIDEO_OV5675
module VIDEO_OV9734
module VMWARE_VMCI_VSOCKETS
module VMXNET3
enable XEN_GRANT_DMA_OPS
enable XEN_PVH
enable XEN_VIRTIO
module XEN_WDT

# Direct-LAN container networking, and UAS for faster USB disks.
module MACVLAN
module MACVTAP
module USB_UAS
# cgroup io.max support.
enable BLK_DEV_THROTTLING

# The OGC fragment asks for the timer trigger, which needs the menu.
module IIO_SW_TRIGGER
module IIO_HRTIMER_TRIGGER

if has X86_64; then
    # Without intel_idle, s2idle may never reach the deepest package state.
    enable INTEL_IDLE
    # Docks whose firmware keeps control of PCIe hotplug.
    enable HOTPLUG_PCI_ACPI

    # snd_pcsp can take card 0 or the default sink. Beeps use INPUT_PCSPKR.
    remove SND_PCSP
    sed -i '/^\(CONFIG_\)\{0,1\}SND_PCSP$/d' expected-configs

    # Laptop power, thermals and hybrid-core scheduling.
    enable ACPI_DPTF
    module DPTF_POWER
    module DPTF_PCH_FIVR
    enable INTEL_HFI_THERMAL
    enable AMD_HFI
    enable PM_QOS_CPU_SYSTEM_WAKEUP

    # Platform devices.
    module USB_XHCI_PCI_RENESAS
    enable DELL_WMI_PRIVACY
    enable DRM_AMD_ISP
    enable STEAM_FF
    module HID_NVIDIA_SHIELD
    enable NVIDIA_SHIELD_FF

    # Interfaces used by Proton, CRIU, QEMU and libcamera.
    enable SCHED_CLASS_EXT
    enable UNICODE
    enable USERFAULTFD
    enable UDMABUF
    enable DMABUF_HEAPS
    enable DMABUF_HEAPS_SYSTEM
    enable KSM
    enable MEM_SOFT_DIRTY

    # Responsiveness under memory and disk pressure.
    enable LRU_GEN
    enable LRU_GEN_ENABLED
    enable SCHED_AUTOGROUP
    enable IOSCHED_BFQ
    enable BFQ_GROUP_IOSCHED
    enable BLK_WBT
    enable BLK_WBT_MQ
    enable NET_SCH_FQ_CODEL
    enable NET_SCH_DEFAULT
    enable DEFAULT_FQ_CODEL

    # Diagnosing freezes and black screens.
    enable SOFTLOCKUP_DETECTOR
    enable DETECT_HUNG_TASK
    enable DRM_PANIC
    enable DYNAMIC_DEBUG
    enable INET_DIAG
    enable INET_TCP_DIAG
    enable INET_UDP_DIAG
    enable INET_RAW_DIAG
    enable INET_DIAG_DESTROY
    enable UNIX_DIAG
    enable PACKET_DIAG
    enable NETLINK_DIAG

    # Displays.
    enable FRAMEBUFFER_CONSOLE_DEFERRED_TAKEOVER
    enable DRM_LOAD_EDID_FIRMWARE
    enable DRM_DISPLAY_DP_AUX_CEC

    # GPU compute memory. fdsdk-config.sh gates this chain on
    # ARCH_ENABLE_MEMORY_HOTREMOVE, which no longer exists.
    enable MEMORY_HOTREMOVE
    enable ZONE_DEVICE
    enable DEVICE_PRIVATE
    module VIRTIO_MEM
    enable PCI_P2PDMA
    enable HSA_AMD_SVM
    enable HSA_AMD_P2P
    enable DRM_XE_GPUSVM

    # Self-encrypting drives.
    enable BLK_SED_OPAL
fi
