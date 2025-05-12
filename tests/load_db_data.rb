require_relative '../lib/camdb'
require 'pry'

db = CamDb.new([
  "axis",
  "hanwha"
])

data = db.data

binding.pry