Real PSPCL billing photos (validation split of the MeterVision annotation work), used as test inputs.
Privacy: the GPS / timestamp band at the bottom was blacked out, EXIF was stripped by re-encoding,
and files carry generic names (no account or meter numbers). Do not add unmasked photos here.

| file | content | expected |
|---|---|---|
| lcd_clear.jpg | clear back-lit LCD | reading 20252 |
| lcd_faint.jpg | unlit / faint grey LCD | reading 13246, not auto-suggested |
| lcd_blurry.jpg | blurry back-lit LCD | not auto-suggested |
| drum.jpg | mechanical drum counter | manual |
| no_display.jpg | display not usable / not detected | manual |
