require_relative '../lib/camdb'
require 'pry'

db = CamDb.new([
  "axis",
  "sony"
])

data = db.data

binding.pry