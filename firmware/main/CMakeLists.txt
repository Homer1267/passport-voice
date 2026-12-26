idf_component_register(
    SRCS "main.c" "vokie_ble.c" "ble_tx_retry.c" "ble_capture_end.c" "ble_audio_mbuf.c" "device_diag.c" "diag_journal.c"
         "ui_status.c" "boot_sound.c" "usb_standby.c"
    INCLUDE_DIRS "."
    REQUIRES bsp bt esp_event esp_driver_usb_serial_jtag esp_hw_support esp_netif esp_timer esp_wifi nvs_flash json esp_pm esp_partition esp_app_format
)

target_add_binary_data(${COMPONENT_LIB}
    "../assets/music/passport-boot-16k.pcm" BINARY)
