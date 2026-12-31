"""Reads the barcode in a picture. It's done here because iPhones' browsers can't. The picture is never saved."""
import zxingcpp

from app import images, openlibrary

FORMATS = [zxingcpp.BarcodeFormat.EAN13, zxingcpp.BarcodeFormat.UPCA]   # the kinds on books and records


def read(data):
    """The numbers of any barcodes found. Each has a check digit, so a wrong one is unlikely."""
    picture = images.opened(data, "L")
    found = [barcode.text for barcode in zxingcpp.read_barcodes(picture, formats=FORMATS)]
    return [code[1:] if len(code) == 13 and code.startswith("0") else code for code in found]   # a US barcode, written the longer way


def search_for(source, codes):
    """What to look up, as (words, search by), or a message if a book's barcode isn't an ISBN."""
    if source is not openlibrary:
        return codes[0], "barcode"
    isbn = next(filter(None, map(openlibrary.isbn13, codes)), None)
    return (isbn, "isbn") if isbn else "That barcode is a shop's, not an ISBN. Look for one that starts with 978, which may be inside the front cover."
