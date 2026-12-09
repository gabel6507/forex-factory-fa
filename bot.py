        positions[key] = (x_left, x_right)
        draw_centered(draw, ((x_left + x_right) // 2, table_top + TABLE_HEADER_HEIGHT // 2), label, FONT_HEAD, GOLD)
        if x_left > table_left:
            draw.line((x_left, table_top + 12, x_left, table_bottom - 8), fill=GRID, width=1)
        x_right = x_left

    row_top = table_top + TABLE_HEADER_HEIGHT
    if not events:
        draw_centered(draw, (IMAGE_WIDTH // 2, row_top + ROW_HEIGHT // 2), "برای امروز رویداد اقتصادی ثبت نشده است", FONT_CELL, WHITE)

    for index, event in enumerate(events):
        row_bottom = row_top + ROW_HEIGHT
        row_color = ROW_A if index % 2 == 0 else ROW_B
        draw.rectangle((table_left + 2, row_top, table_right - 2, row_bottom), fill=row_color)
        draw.line((table_left + 8, row_bottom, table_right - 8, row_bottom), fill=GRID, width=1)

        # Time
        x1, x2 = positions["time"]
        draw_centered(draw, ((x1 + x2) // 2, row_top + ROW_HEIGHT // 2), event.get("local_time", "--:--"), FONT_CELL, WHITE, direction="ltr")

        # Currency chip
        x1, x2 = positions["currency"]
        currency = str(event.get("currency") or "—").upper()
        draw.rounded_rectangle((x1 + 28, row_top + 31, x2 - 28, row_top + 81), radius=12, fill="#304B63", outline="#58748B", width=1)
        draw_centered(draw, ((x1 + x2) // 2, row_top + ROW_HEIGHT // 2), currency, FONT_CELL, WHITE, direction="ltr")

        # Impact pill
        x1, x2 = positions["impact"]
        impact = str(event.get("impact") or "low").lower()
        impact_color = IMPACT_COLORS.get(impact, IMPACT_COLORS["low"])
        draw.rounded_rectangle((x1 + 24, row_top + 31, x2 - 24, row_top + 81), radius=12, fill=impact_color)
        draw_centered(draw, ((x1 + x2) // 2, row_top + ROW_HEIGHT // 2), IMPACT_FA.get(impact, "کم"), FONT_CELL, WHITE)

        # Event title
        x1, x2 = positions["title"]
        title = event.get("title_fa") or event.get("title") or "—"
        lines = wrap_text(title, FONT_CELL, x2 - x1 - 52, max_lines=2)
        if len(lines) == 1:
            draw_centered(draw, ((x1 + x2) // 2, row_top + ROW_HEIGHT // 2), lines[0], FONT_CELL, WHITE)
        else:
            draw_centered(draw, ((x1 + x2) // 2, row_top + 39), lines[0], FONT_CELL, WHITE)
            draw_centered(draw, ((x1 + x2) // 2, row_top + 78), lines[1], FONT_CELL, WHITE)

        # Actual / forecast / previous values (keep numbers readable LTR)
        for key in ("actual", "forecast", "previous"):
            x1, x2 = positions[key]
            value = event.get(key)
            value = "—" if value in (None, "") else str(value)
            draw_centered(draw, ((x1 + x2) // 2, row_top + ROW_HEIGHT // 2), value, FONT_CELL, WHITE, direction="ltr")
        row_top = row_bottom

    # Footer
    footer_y = table_bottom + FOOTER_HEIGHT // 2
    draw.line((MARGIN_X + 20, table_bottom + 25, IMAGE_WIDTH - MARGIN_X - 20, table_bottom + 25), fill=GOLD_DARK, width=2)
    draw_centered(draw, (IMAGE_WIDTH // 2, footer_y), f"تعداد رویدادها: {persian_digits(len(events))}   |   منبع داده: ShowMyTrades", FONT_SMALL, MUTED)

    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


# ------------------------------ Telegram ------------------------------
def send_to_telegram(image_file):
    logging.info("Sending daily calendar to Telegram...")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    caption = "تقویم اقتصادی روزانه فارکس | Forex Factory_Fa\nترجمه فارسی رویدادها | ساعت رسمی تهران"
    response = requests.post(
        url,
        data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption},
        files={"photo": ("forex_factory_fa.png", image_file, "image/png")},
        timeout=90,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")
    logging.info("Telegram message sent successfully")


def main():
    require_secrets()
    logging.info("Forex Factory_Fa daily bot started")
    events = get_today_events()
    if events:
        events = translate_events(events)
    image_file = draw_calendar_image(events)
    send_to_telegram(image_file)
    logging.info("Forex Factory_Fa daily bot completed")


if __name__ == "__main__":
    main()
