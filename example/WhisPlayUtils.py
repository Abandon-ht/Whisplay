import os
import time
import sys
from PIL import Image, ImageDraw, ImageFont

# Add driver path
sys.path.append(os.path.abspath("../Driver"))
from WhisPlay import WhisPlayBoard

class WhisPlayScroller:
    def __init__(self, font_path="AliBaBa_PuHuiTi_R_38.ttf", font_size=24):
        """Initialize display board and load resources."""
        self.board = WhisPlayBoard()
        self.W, self.H = self.board.LCD_WIDTH, self.board.LCD_HEIGHT
        self.board.set_backlight(50)
        
        if not os.path.exists(font_path):
            print(f"Warning: Font file {font_path} not found. Using default.")
            self.font = ImageFont.load_default()
        else:
            self.font = ImageFont.truetype(font_path, font_size)
        
        self.font_size = font_size

    def _wrap_text(self, text, max_width):
        """Wraps text into multiple lines based on pixel width."""
        lines = []
        current_line = ""
        for char in text:
            test_line = current_line + char
            if self.font.getlength(test_line) <= max_width:
                current_line = test_line
            else:
                lines.append(current_line)
                current_line = char
        lines.append(current_line)
        return lines

    def _render_to_board(self, pil_img):
        """Converts RGB888 to RGB565 and pushes to the LCD hardware."""
        img_rgb = pil_img.convert('RGB')
        pixel_data = bytearray()
        raw_data = img_rgb.tobytes()
        
        for i in range(0, len(raw_data), 3):
            r, g, b = raw_data[i], raw_data[i+1], raw_data[i+2]
            # Manual RGB888 to RGB565 conversion
            rgb565 = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            pixel_data.append((rgb565 >> 8) & 0xFF)
            pixel_data.append(rgb565 & 0xFF)
            
        self.board.draw_image(0, 0, self.W, self.H, list(pixel_data))

    def display_content(self, text, sticker_path=None, speed=3, loop=False):
        """
        Renders text and an optional image, handling vertical scrolling.
        
        Args:
            text (str): String to display.
            sticker_path (str): Path to image file.
            speed (int): Scroll step in pixels.
            loop (bool): Whether to restart scrolling after completion.
        """
        lines = self._wrap_text(text, self.W - 10)
        line_height = self.font_size + 8
        content_h = len(lines) * line_height + 20
        
        sticker = None
        if sticker_path and os.path.exists(sticker_path):
            sticker = Image.open(sticker_path).convert("RGBA")
            sticker.thumbnail((80, 80))
            content_h += sticker.height + 20

        total_h = max(content_h, self.H)
        canvas = Image.new('RGB', (self.W, total_h), color=(0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        
        curr_y = 10
        for line in lines:
            draw.text((5, curr_y), line, font=self.font, fill=(255, 255, 255))
            curr_y += line_height
        
        if sticker:
            curr_y += 10
            canvas.paste(sticker, ((self.W - sticker.width) // 2, curr_y), sticker)
            curr_y += sticker.height

        try:
            while True:
                if content_h <= self.H:
                    # Static display if content fits screen
                    self._render_to_board(canvas.crop((0, 0, self.W, self.H)))
                    if not loop: 
                        break
                    time.sleep(1)
                else:
                    # Vertical scrolling animation
                    for y_offset in range(0, content_h - self.H + 40, speed):
                        viewport = canvas.crop((0, y_offset, self.W, y_offset + self.H))
                        self._render_to_board(viewport)
                        time.sleep(0.01)
                    
                    if not loop: 
                        break
                    time.sleep(1) 
        except KeyboardInterrupt:
            pass

    def close(self):
        """Release hardware resources."""
        self.board.cleanup()